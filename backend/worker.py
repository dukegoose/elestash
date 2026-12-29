"""Async background queue: enrichment (extraction, transcription, previews) + embeddings."""
import asyncio
import logging

from . import media, security
from .db import Repo

log = logging.getLogger("elestash.worker")
TEXT_EXTS = media.TEXT_EXTS


def process_item(state, iid: int, embed_only: bool = False) -> str:
    """Synchronous enrichment for one item; returns final processing_status. Never raises."""
    repo: Repo = state.repo
    uid = repo.item_owner(iid)  # everything below is scoped to the item's owner
    item = repo.get_item(uid, iid) if uid else None
    if not item:
        return "error"
    repo.update_item(uid, iid, processing_status="processing")
    failures: list[str] = []
    try:
        if not embed_only:
            parts, meta = [], dict(item["meta"])
            for a in item["assets"]:
                path = state.settings.upload_dir / repo.get_asset(uid, a["id"])["stored_name"]
                ext = path.suffix.lstrip(".").lower()
                try:
                    if ext == "pdf":
                        parts.append(media.extract_pdf(path))
                    elif ext in TEXT_EXTS:
                        parts.append(media.extract_text_file(path))
                    elif a["kind"] in ("voice", "video"):
                        parts.append(state.transcriber.transcribe(path))
                except Exception as e:
                    failures.append(f"{a['filename']}: {str(e)[:120]}")
            if item["url"]:
                _process_url(state, item, parts, meta, failures)
            repo.update_item(uid, iid, content="\n\n".join(p for p in parts if p), meta=meta)
            fresh = repo.get_item(uid, iid)
            if not fresh["title"] or fresh["title"] == fresh["url"]:
                t = meta.get("title")
                if t:
                    repo.update_item(uid, iid, title=t[:200])
        try:
            vec = state.embedder.embed([repo.embed_text(iid)])[0]
            repo.set_embedding(iid, vec)
        except Exception as e:
            failures.append(f"embedding: {str(e)[:120]}")
        status = "partial" if failures else "ready"
        if failures:
            meta = repo.get_item(uid, iid)["meta"]
            meta["processing_errors"] = failures
            repo.update_item(uid, iid, meta=meta)
    except Exception:
        log.exception("processing item %s failed", iid)
        status = "error"
    repo.update_item(uid, iid, processing_status=status)
    return status


def _process_url(state, item, parts, meta, failures):
    url = item["url"]
    if media.is_video_url(url):
        try:
            res = media.process_video_link(url, state.transcriber, state.settings.max_upload_mb)
        except security.SSRFError as e:
            failures.append(f"blocked: {e}")
            return
        meta.update({k: res[k] for k in ("title", "description", "uploader", "duration", "method") if res.get(k)})
        if res["text"]:
            parts.append(res["text"])
        else:
            failures.append(f"video: {res['error']}")
            state.repo.add_manual_tags(item["user_id"], item["id"], ["needs-media"])
    elif not state.settings.disable_link_previews:
        try:
            pv = media.link_preview(url)
            meta.update({k: pv[k] for k in ("title", "description", "image") if pv.get(k)})
            if pv["text"]:
                parts.append(pv["text"])
        except Exception as e:
            failures.append(f"preview: {str(e)[:120]}")


class Worker:
    def __init__(self, state):
        self.state, self.q, self.loop, self.task = state, None, None, None

    async def start(self):
        self.loop, self.q = asyncio.get_running_loop(), asyncio.Queue()
        self.task = asyncio.create_task(self._run())
        for i in await asyncio.to_thread(self.state.repo.pending_item_ids):  # resume after restart
            self.q.put_nowait((i, False))

    async def stop(self):
        if self.task:
            self.task.cancel()

    def submit(self, iid: int, embed_only: bool = False):
        """Thread-safe; no-op before start() (startup re-queues pending items)."""
        if self.loop:
            self.loop.call_soon_threadsafe(self.q.put_nowait, (iid, embed_only))

    async def _run(self):
        while True:
            iid, embed_only = await self.q.get()
            try:
                await asyncio.to_thread(process_item, self.state, iid, embed_only)
            except Exception:
                log.exception("worker job failed")
