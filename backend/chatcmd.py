"""Chat/email commands (#17, #42). Called only AFTER the sender is authenticated; returns a reply, or None = "not a command, save it"."""
import re
import time

from .db import COLOR_NAMES, norm_color, norm_tag
from .service import AppState, CHAT_SOURCES, sync_auto_tags, try_color

WINDOW = 600  # seconds a just-stashed item accepts bare follow-ups
CREATE_RE = re.compile(r"^[#/]createlist\s+(.{1,100})$", re.I | re.S)
ADD_RE = re.compile(r"^add\s+(.{1,500}?)\s+to\s+(?:my\s+|the\s+)?(.{1,100}?)\s+list\.?$", re.I | re.S)
TOKEN_RE = re.compile(r'#[\w/-]{1,60}|page:"[^"\n]{1,60}"|page:[\w-]{1,60}|[A-Za-z]+|#[0-9a-fA-F]{6}', re.I)
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")


def _list_key(name: str) -> str:
    n = re.sub(r"\s+", " ", name.strip().lower())
    return n[:-5].strip() if n.endswith(" list") else n


def find_or_create_list(state: AppState, uid: int, name: str, source: str) -> tuple[int, bool]:
    name = re.sub(r"\s+", " ", name.strip())
    key = _list_key(name)
    for r in state.repo.q("SELECT id, title FROM items WHERE user_id=? AND kind='checklist' AND deleted_at IS NULL "
                          "ORDER BY archived, id", uid):
        if _list_key(r["title"]) == key:
            return r["id"], False
    iid = state.repo.create_item(uid, title=name[:200], kind="checklist", source=source if source in CHAT_SOURCES else "api",
                                 status="pending" if state.worker else "ready")
    sync_auto_tags(state.repo, uid, iid)
    if state.worker:
        state.worker.submit(iid)
    return iid, True


def _last_item(state: AppState, uid: int, source: str) -> int | None:
    v = state.repo.kv_get(f"last:{uid}:{source}")
    if not v or time.time() - v.get("at", 0) > WINDOW:
        return None
    return v["id"] if state.repo.q1("SELECT 1 x FROM items WHERE id=? AND user_id=? AND deleted_at IS NULL", v["id"], uid) else None


def try_command(state: AppState, uid: int, source: str, text: str) -> str | None:
    text = (text or "").strip()
    if not text:
        return None
    if (reply := try_color(state, uid, text)) is not None:
        return reply
    if m := CREATE_RE.match(text):
        iid, new = find_or_create_list(state, uid, m[1], source)
        return f"{'Created list' if new else 'List already exists'}: {state.repo.get_item(uid, iid, False)['title']} (#{iid})"
    if m := ADD_RE.match(text):
        rows = [r.strip() for r in re.split(r",|\band\b|\n", m[1]) if r.strip()][:30]
        if not rows:
            return None
        iid, new = find_or_create_list(state, uid, m[2], source)
        for r in rows:
            state.repo.add_check(uid, iid, r[:1000])
        t = state.repo.get_item(uid, iid, False)["title"]
        return f"Added {len(rows)} to {t}{' (new list)' if new else ''} ✓"
    return _followup(state, uid, source, text)


def _followup(state: AppState, uid: int, source: str, text: str) -> str | None:
    """A message made only of #tags, page:Names and colour names applies to the item stashed in the last 10 minutes."""
    toks = TOKEN_RE.findall(text)
    if not toks or re.sub(TOKEN_RE, "", text).strip():
        return None
    tags, pages, color = [], [], None
    for t in toks:
        low = t.lower()
        if low.startswith("page:"):
            pages.append(t[5:].strip('"'))
        elif HEX_RE.fullmatch(t) and color is None:
            color = norm_color(t)
        elif t.startswith("#"):
            tags.append(norm_tag(t[1:]))
        elif low in COLOR_NAMES and color is None:
            color = low
        else:
            return None  # an ordinary word: this is a note, not a follow-up
    iid = _last_item(state, uid, source)
    if iid is None:
        return None
    try:
        if tags:
            state.repo.add_manual_tags(uid, iid, tags)
        if pages:
            state.repo.add_to_pages(uid, iid, pages)
        if color:
            state.repo.update_item(uid, iid, color=color)
    except ValueError as e:
        return str(e)
    return f"Added to #{iid} ✓"
