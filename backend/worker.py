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
                asset_row = repo.get_asset(uid, a["id"])
                if asset_row is None:  # deleted mid-processing
                    continue
                path = state.settings.upload_dir / asset_row["stored_name"]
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
            if item["url"] and (meta.get("browser") or {}).get("fetch_preview") is not False:  # browser captures can opt out of any outbound fetch
                _process_url(state, item, parts, meta, failures)
            parts.append(repo.ocr_block(iid))  # saved per-asset OCR text, rebuilt each pass so it is never duplicated
            repo.update_item(uid, iid, content="\n\n".join(p for p in parts if p), meta=meta)
            fresh = repo.get_item(uid, iid)
            if not fresh:  # deleted mid-processing
                return "error"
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
            cur = repo.get_item(uid, iid)
            if not cur:
                return "error"
            meta = cur["meta"]
            meta["processing_errors"] = failures
            repo.update_item(uid, iid, meta=meta)
    except Exception:
        log.exception("processing item %s failed", iid)
        status = "error"
    repo.update_item(uid, iid, processing_status=status)
    if not embed_only and state.worker:
        for a in item["assets"]:
            state.worker.submit_asset(a["id"])
    return status


REFRESH_KEY = "ocr_refresh:dark_page"  # kv: {"todo": [asset ids], "finished": bool}


def process_asset(state, asset_id: str, refresh: bool = False) -> None:
    """OCR / PDF preview for one asset. Adds only OCR text and the preview: no refetching, no transcription, no title/tag/body
    changes, and updated_at is left alone. Never raises. Final statuses (done/failed/skipped) are never redone."""
    repo, cfg = state.repo, state.settings
    try:
        job = repo.asset_job(asset_id)
        if not job or not job["live"]:  # gone, in Trash (restore re-queues it) or expired
            return
        path = cfg.upload_dir / job["stored_name"]
        ext, proc = path.suffix.lstrip(".").lower(), repo.asset_proc(asset_id)
        if refresh:  # one-time redo of finished OCR for dark-background photos; old text stays unless the new pass gives text
            if ext in media.OCR_EXTS and state.ocr_ready and cfg.ocr and cfg.ocr_backfill and proc.get("ocr_status") == "done" \
                    and repo.prefs(job["user_id"]).get("ocr_enabled", True):
                res = media.ocr_image(path, cfg.ocr_langs, refresh=True)
                if res.status == "done" and res.text:
                    before = repo.ocr_block(job["item_id"])
                    if repo.set_proc(asset_id, ocr_text=res.text):
                        _swap_ocr_text(state, job["item_id"], before)
            return
        if ext in media.OCR_EXTS and state.ocr_ready and cfg.ocr and repo.prefs(job["user_id"]).get("ocr_enabled", True) \
                and proc.get("ocr_status") not in ("done", "failed", "skipped"):
            res = media.ocr_image(path, cfg.ocr_langs)
            if res.status != "unavailable":
                before = repo.ocr_block(job["item_id"])
                if not repo.set_proc(asset_id, ocr_status=res.status, ocr_text=res.text, ocr_error=res.error or None):
                    return  # asset deleted while recognizing: discard
                _swap_ocr_text(state, job["item_id"], before)
        elif ext == "pdf" and cfg.pdf_previews and proc.get("preview_status") not in ("done", "failed", "skipped"):
            name = f"{asset_id}.jpg"
            err = media.render_pdf_preview(path, cfg.preview_dir / name)
            ok = repo.set_proc(asset_id, preview_status="failed" if err else "done", preview_filename=None if err else name, preview_error=err)
            if not ok:  # asset deleted while rendering: discard the late file
                (cfg.preview_dir / name).unlink(missing_ok=True)
    except Exception:
        log.exception("asset processing %s failed", asset_id)


def _swap_ocr_text(state, iid: int, before: str):
    """Replace the OCR part at the end of items.content, leaving everything else (link text, transcripts) as it was."""
    repo = state.repo
    after = repo.ocr_block(iid)
    if after == before:
        return
    row = repo.q1("SELECT content FROM items WHERE id=?", iid)
    if not row:
        return
    base = row["content"]
    if before and base.endswith(before):
        base = base[:-len(before)].rstrip("\n")
    repo.set_content_quiet(iid, "\n\n".join(x for x in (base, after) if x))
    try:
        repo.set_embedding(iid, state.embedder.embed([repo.embed_text(iid)])[0])
    except Exception:
        log.exception("re-embedding item %s after OCR failed", iid)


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


def is_slow(repo: Repo, iid: int, embed_only: bool) -> bool:
    """Audio/video transcription and video links go to the slow lane; everything else is fast."""
    if embed_only:
        return False
    r = repo.q1("SELECT url FROM items WHERE id=?", iid)
    if r and r["url"] and media.is_video_url(r["url"]):
        return True
    return repo.q1("SELECT 1 x FROM assets WHERE item_id=? AND kind IN ('voice','video')", iid) is not None


class Worker:
    def __init__(self, state):
        self.state, self.loop, self.tasks = state, None, []
        self.fast = self.slow = None
        self.pending: set[tuple[int, bool]] = set()  # only touched on the event-loop thread
        self.media_q = None  # asyncio.PriorityQueue of (priority, seq, asset_id): 0 = new upload, 1 = backfill
        self.media_pending: set[str] = set()
        self.seq = 0
        self.done_count = 0

    async def start(self):
        if self.state.settings.ocr_backfill:
            await self._refresh_snapshot()  # before the media worker exists, so backfill results never count as "already done"
        self.loop, self.fast, self.slow = asyncio.get_running_loop(), asyncio.Queue(), asyncio.Queue()
        self.media_q = asyncio.PriorityQueue()
        self.tasks = [asyncio.create_task(self._run(self.fast)), asyncio.create_task(self._run(self.slow)), asyncio.create_task(self._run_media())]
        for i in await asyncio.to_thread(self.state.repo.pending_item_ids):  # resume after restart
            await self._enqueue(i, False)
        if self.state.settings.ocr_backfill:
            await self._backfill(None)
            await self._refresh_start()

    async def stop(self):
        for t in self.tasks:
            t.cancel()

    async def _enqueue(self, iid: int, embed_only: bool):
        if (iid, False) in self.pending or (iid, embed_only) in self.pending:
            return  # a full pass (or the same job) is already queued
        self.pending.add((iid, embed_only))
        slow = await asyncio.to_thread(is_slow, self.state.repo, iid, embed_only)
        (self.slow if slow else self.fast).put_nowait((iid, embed_only))

    def submit(self, iid: int, embed_only: bool = False):
        """Thread-safe; no-op before start() (startup re-queues pending items)."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(self._enqueue(iid, embed_only), self.loop)

    async def _run(self, q):
        while True:
            iid, embed_only = await q.get()
            self.pending.discard((iid, embed_only))
            try:
                await asyncio.to_thread(process_item, self.state, iid, embed_only)
            except Exception:
                log.exception("worker job failed")

    # ---- image text + PDF previews: one job at a time, on their own queue ----
    def _put_assets(self, ids, prio: int, refresh: bool = False):
        for aid in ids:
            key = f"{aid}:refresh" if refresh else aid  # a refresh job never collides with a normal job for the same asset
            if key not in self.media_pending:
                self.media_pending.add(key)
                self.seq += 1
                self.media_q.put_nowait((prio, self.seq, aid, refresh))

    async def _refresh_snapshot(self):
        """Once: record which assets already have finished OCR (kv, so a restart resumes the same list)."""
        repo = self.state.repo
        if not (self.state.ocr_ready and self.state.settings.ocr):
            return  # try again on a later start
        if await asyncio.to_thread(repo.kv_get, REFRESH_KEY) is None:
            await asyncio.to_thread(repo.kv_set, REFRESH_KEY, {"todo": await asyncio.to_thread(repo.assets_ocr_done), "finished": False})

    async def _refresh_start(self):
        """Queue the one-time refresh from the snapshot; progress (assets still to consider) lives in kv."""
        repo = self.state.repo
        if not (self.state.ocr_ready and self.state.settings.ocr):
            return  # try again on a later start
        st = await asyncio.to_thread(repo.kv_get, REFRESH_KEY)
        if st is None:
            return  # no snapshot before backfill: never take one late
        if st.get("finished"):
            return
        if not st["todo"]:
            await asyncio.to_thread(repo.kv_set, REFRESH_KEY, {"todo": [], "finished": True})
            return
        log.info("OCR dark-background refresh: %d assets queued", len(st["todo"]))
        self._put_assets(st["todo"], 1, True)

    def _refresh_mark(self, aid: str):
        repo = self.state.repo
        st = repo.kv_get(REFRESH_KEY) or {"todo": []}
        todo = [a for a in st["todo"] if a != aid]
        repo.kv_set(REFRESH_KEY, {"todo": todo, "finished": not todo})

    def submit_asset(self, asset_id: str):
        """Thread-safe; new uploads and restores go ahead of backfill."""
        if self.loop:
            self.loop.call_soon_threadsafe(self._put_assets, [asset_id], 0)

    def submit_backfill(self, uid: int | None = None):
        """Queue every unfinished image/PDF (newest first) at low priority. Thread-safe."""
        if self.loop:
            asyncio.run_coroutine_threadsafe(self._backfill(uid), self.loop)

    async def _backfill(self, uid):
        ids = await asyncio.to_thread(self.state.repo.assets_needing_work, uid)
        if ids:
            log.info("OCR/preview backfill: %d assets queued", len(ids))
        self._put_assets(ids, 1)

    async def _run_media(self):
        while True:
            prio, _, aid, refresh = await self.media_q.get()
            try:
                await asyncio.to_thread(process_asset, self.state, aid, refresh)
                if refresh:
                    await asyncio.to_thread(self._refresh_mark, aid)
            except Exception:
                log.exception("media job failed")
            self.media_pending.discard(f"{aid}:refresh" if refresh else aid)
            self.done_count += 1
            if prio and (self.done_count % 25 == 0 or self.media_q.empty()):
                log.info("OCR/preview backfill: %d processed, %d waiting", self.done_count, self.media_q.qsize())
