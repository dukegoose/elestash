"""Chat/email commands (#17, #42). Called only AFTER the sender is authenticated; returns a reply, or None = "not a command, save it"."""
import json
import re
import time
from datetime import UTC, datetime

from .db import COLOR_NAMES, norm_color, norm_tag
from .reminders import _clock, _zone, default_time, next_occurrence, parse_recurrence, parse_when_ex, to_iso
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


REMIND_RE = re.compile(r"^remind\s+me\s+(?:to\s+|about\s+|that\s+)?(.{1,600})$", re.I | re.S)
DAYW = r"(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*"
WHEN_STRIP = re.compile(
    r"\b(?:every\s+(?:weekday|day|month|" + DAYW + r"(?:[\s,&]+(?:and\s+)?" + DAYW + r")*)|daily|weekdays|monthly(?:\s+on\s+the\s+\d+(?:st|nd|rd|th))?"
    r"|later today|this evening|tomorrow(?:\s+(?:morning|evening))?|tonight|today|next week|this weekend|(?:next\s+|on\s+)?" + DAYW +
    r"|in\s+(?:an?|\d+)\s*(?:minute|min|hour|hr|day|week)s?|\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?)\b|(?:\bat\s+)?\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\bat\s+\d{1,2}:\d{2}\b", re.I)
ASK_TTL = 600


def _fmt(state, uid, due_iso: str) -> str:
    z = _zone(state.repo.prefs(uid).get("timezone"))
    return datetime.fromisoformat(due_iso).astimezone(z).strftime("%a %d %b %H:%M")


def _schedule(state, uid, title: str, when: str) -> tuple[str, str] | None:
    """Create the reminder from plain language -> (due iso, recurrence json|None, defaulted) or None if not understood."""
    prefs = state.repo.prefs(uid)
    tz, dflt = prefs.get("timezone") or "UTC", default_time(prefs)
    rule, clock, now = parse_recurrence(when), _clock(when.lower()), datetime.now(UTC)
    if rule:
        due, defaulted = next_occurrence(rule, now, tz, now, clock or dflt), clock is None
    else:
        due, defaulted = parse_when_ex(when, now, tz, dflt)
        if not due:
            return None
    return to_iso(due), json.dumps(rule) if rule else None, defaulted


def _remind(state, uid, text: str) -> str | None:
    """#47: 'remind me to X <when>'. Day only -> default time, confirmed, and a quick reply can change it;
    no time at all -> ask. State lives in kv under rpending:{uid} and is removed with the user."""
    key, now = f"rpending:{uid}", time.time()
    pend = state.repo.kv_get(key)
    if pend and now - pend.get("at", 0) > ASK_TTL:
        state.repo.x("DELETE FROM kv WHERE key=?", key)
        pend = None
    if m := REMIND_RE.match(text):
        title = re.sub(r"\s+", " ", WHEN_STRIP.sub(" ", m[1])).strip(" ,.-") or m[1].strip()
        got = _schedule(state, uid, title, m[1])
        if not got:
            state.repo.kv_set_user(uid, key, {"title": title[:500], "at": now})
            return "When should I remind you? Reply with a time, e.g. “tomorrow at 3pm” or “every weekday at 8am”."
        state.repo.x("DELETE FROM kv WHERE key=?", key)
        return _create(state, uid, title[:500], got)
    if not pend:
        return None
    if "rid" in pend:  # changing the time of the reminder just set
        clock = _clock(text.lower())
        r = state.repo.get_reminder(uid, pend["rid"])
        if not clock or not r or r["status"] != "pending":
            return None
        z = _zone(state.repo.prefs(uid).get("timezone"))
        d = datetime.fromisoformat(r["due_at"]).astimezone(z).replace(hour=clock[0], minute=clock[1])
        state.repo.update_reminder(uid, r["id"], due_at=to_iso(d))
        state.repo.x("DELETE FROM kv WHERE key=?", key)
        return f"Moved to {_fmt(state, uid, to_iso(d))} ✓"
    got = _schedule(state, uid, pend["title"], text)  # answer to "when?"
    if not got:
        return None
    state.repo.x("DELETE FROM kv WHERE key=?", key)
    return _create(state, uid, pend["title"], got)


LIST_RE = re.compile(r"^(?:list|show|what are)\s+(?:my\s+)?reminders\??$", re.I)
CANCEL_RE = re.compile(r"^(?:cancel|delete)\s+(?:reminder\s+)?#?(\d{1,9})$", re.I)
MOVE_RE = re.compile(r"^(?:move|reschedule)\s+(?:reminder\s+)?#?(\d{1,9})\s+to\s+(.{1,100})$", re.I)


def _manage(state, uid, text: str) -> str | None:
    """#50: list / cancel / move reminders. Every lookup is scoped to the caller, so other users' ids simply don't exist."""
    if LIST_RE.match(text):
        rows = state.repo.list_reminders(uid, True)[:20]
        if not rows:
            return "No upcoming reminders."
        return "Upcoming reminders:\n" + "\n".join(
            f"#{r['id']} {r['title'] or 'Item #' + str(r['item_id'])} — {_fmt(state, uid, r['due_at'])}"
            + (f" (repeats {_every(r['recurrence'])})" if r["recurrence"] else "") for r in rows)
    if m := CANCEL_RE.match(text):
        r = state.repo.get_reminder(uid, int(m[1]))
        if not r or r["status"] != "pending":
            return f"No such upcoming reminder #{m[1]}."
        state.repo.delete_reminder(uid, r["id"])
        return f"Cancelled #{r['id']} “{r['title']}” ✓"
    if m := MOVE_RE.match(text):
        r = state.repo.get_reminder(uid, int(m[1]))
        if not r or r["status"] != "pending":
            return f"No such upcoming reminder #{m[1]}."
        prefs = state.repo.prefs(uid)
        due, _ = parse_when_ex(m[2], datetime.now(UTC), prefs.get("timezone") or "UTC", default_time(prefs))
        if not due:
            return "I couldn't read that time. Try “move 3 to tomorrow 5pm”."
        state.repo.update_reminder(uid, r["id"], due_at=to_iso(due))
        return f"Moved #{r['id']} to {_fmt(state, uid, to_iso(due))} ✓"
    return None


def _create(state, uid, title, got) -> str:
    due, rule, defaulted = got
    rid = state.repo.create_reminder(uid, title, due, recurrence=rule)
    msg = f"Reminder set: “{title}” — {_fmt(state, uid, due)}" + (f". Repeats {_every(rule)}" if rule else "")
    if defaulted:
        state.repo.kv_set_user(uid, f"rpending:{uid}", {"rid": rid, "at": time.time()})
        msg += ". Reply with a time (e.g. “at 4pm”) within 10 minutes to change it"
    return msg + " ✓"


def _every(rule_json: str) -> str:
    r = json.loads(rule_json)
    return {"daily": "every day", "weekdays": "every weekday", "monthly": "monthly"}.get(r["freq"]) or \
        "every " + ", ".join(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][d] for d in r["days"])


def try_command(state: AppState, uid: int, source: str, text: str, allow_reminders: bool = True) -> str | None:
    text = (text or "").strip()
    if not text:
        return None
    if allow_reminders and (reply := _manage(state, uid, text) or _remind(state, uid, text)) is not None:
        return reply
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
