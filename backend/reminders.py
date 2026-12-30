"""Plain-language reminder parsing + due-reminder delivery."""
import asyncio
import json
import logging
import re
import smtplib
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger("elestash.reminders")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
UNITS = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 604800}


def _clock(text: str):
    """Find 'at 5pm' / '17:30' / '5:30 pm' -> (hour, minute) or None."""
    m = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text) or re.search(r"\b(?:at\s+)?(\d{1,2}):(\d{2})\b()", text)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return (h, mi) if h < 24 and mi < 60 else None


def default_time(prefs: dict) -> tuple[int, int]:
    try:
        h, m = (int(x) for x in str(prefs.get("default_reminder_time") or "09:00").split(":"))
        return (h, m) if 0 <= h < 24 and 0 <= m < 60 else (9, 0)
    except ValueError:
        return (9, 0)


def parse_when(text: str, now: datetime | None = None, tz: str = "UTC", default=(9, 0)) -> datetime | None:
    """Parse presets and plain language; returns an aware UTC datetime, or None if not understood."""
    return parse_when_ex(text, now, tz, default)[0]


def parse_when_ex(text: str, now: datetime | None = None, tz: str = "UTC", default=(9, 0)) -> tuple[datetime | None, bool]:
    """Like parse_when, plus whether the time of day came from `default` (the user gave only a day)."""
    try:
        return _parse_when(text, now, tz, default)
    except OverflowError:  # absurdly large relative interval
        return None, False


def _zone(tz):
    try:
        return ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return UTC


def _parse_when(text: str, now: datetime | None, tz: str, default=(9, 0)):
    z = _zone(tz)
    now = (now or datetime.now(UTC)).astimezone(z)
    t = text.strip().lower()
    clock = _clock(t)
    used_default = False

    def at(d: datetime, named=None):
        nonlocal used_default
        if not clock and not named:
            used_default = True
        h, m = clock or named or default
        return d.replace(hour=h, minute=m, second=0, microsecond=0)

    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = None
    if iso := re.search(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?", t):
        try:
            r = datetime.fromisoformat(iso.group(0)).replace(tzinfo=z)
            if len(iso.group(0)) == 10:
                r = at(r)
        except ValueError:
            return None, False
    elif m := re.search(r"\bin\s+(?:an?|(\d+))\s*(minute|min|hour|hr|day|week)s?\b", t):
        r = now + timedelta(seconds=int(m.group(1) or 1) * UNITS[m.group(2)])
    elif "later today" in t:
        r = now + timedelta(hours=3)
    elif "tonight" in t or "this evening" in t:
        r = at(day0, (20, 0))
    elif "tomorrow" in t:
        d = day0 + timedelta(days=1)
        r = at(d, (8, 0) if "morning" in t else (18, 0) if "evening" in t else None)
    elif "next week" in t:
        r = at(day0 + timedelta(days=7 - day0.weekday()))
    elif "weekend" in t:
        r = at(day0 + timedelta(days=(5 - day0.weekday()) % 7 or 7), (10, 0))
    elif m := re.search(r"\b(?:next\s+|on\s+)?(" + "|".join(DAYS) + r")\b", t):
        delta = (DAYS.index(m.group(1)) - day0.weekday()) % 7 or 7
        r = at(day0 + timedelta(days=delta))
    elif "today" in t or clock:
        r = at(day0)
        if r <= now and "today" not in t:
            r += timedelta(days=1)
    return (r.astimezone(UTC), used_default) if r else (None, False)


# ---------- recurrence (#45): {freq: daily|weekdays|weekly|monthly, days: [0-6 Mon..Sun], day: 1-31} ----------
ABBR = {d[:3]: i for i, d in enumerate(DAYS)}


def parse_recurrence(text: str) -> dict | None:
    t = text.lower()
    if re.search(r"\b(every\s+weekday|weekdays)\b", t):
        return {"freq": "weekdays"}
    if re.search(r"\b(daily|every\s*day)\b", t):
        return {"freq": "daily"}
    if re.search(r"\b(monthly|every\s+month)\b", t):
        m = re.search(r"\bon\s+the\s+(\d{1,2})(?:st|nd|rd|th)\b", t)
        return {"freq": "monthly", "day": int(m.group(1))} if m and 1 <= int(m.group(1)) <= 31 else {"freq": "monthly"}
    if m := re.search(r"\bevery\s+((?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*[\s,&]*(?:and\s+)?)+)", t):
        days = sorted({ABBR[w[:3]] for w in re.findall(r"(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*", m.group(1))})
        return {"freq": "weekly", "days": days}
    return None


def valid_recurrence(r) -> dict | None:
    """Whitelist a user-supplied rule; raises ValueError if malformed."""
    if not isinstance(r, dict) or r.get("freq") not in ("daily", "weekdays", "weekly", "monthly"):
        raise ValueError("recurrence.freq must be daily, weekdays, weekly or monthly")
    out = {"freq": r["freq"]}
    if r["freq"] == "weekly":
        d = r.get("days")
        if not isinstance(d, list) or not d or any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 6 for x in d):
            raise ValueError("weekly recurrence needs days: a list of 0 (Mon) to 6 (Sun)")
        out["days"] = sorted(set(d))
    if r["freq"] == "monthly" and r.get("day") is not None:
        if isinstance(r["day"], bool) or not isinstance(r["day"], int) or not 1 <= r["day"] <= 31:
            raise ValueError("monthly day must be 1-31")
        out["day"] = r["day"]
    return out


def _matches(rule: dict, d) -> bool:
    f = rule["freq"]
    if f == "daily":
        return True
    if f == "weekdays":
        return d.weekday() < 5
    if f == "weekly":
        return d.weekday() in rule["days"]
    last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return d.day == min(rule.get("day", 1), last.day)  # monthly clamps to the month's last day


def next_occurrence(rule: dict, due: datetime, tz: str, after: datetime, time: tuple[int, int] | None = None) -> datetime:
    """First matching local date strictly after `after` (and after `due`), at the same local wall-clock time as `due`
    (or `time`), so DST shifts never move the reminder. Missed occurrences are skipped, not replayed."""
    z = _zone(tz)
    base = max(due, after).astimezone(z)
    h, m = time or (due.astimezone(z).hour, due.astimezone(z).minute)
    rule = {**rule, "day": rule.get("day") or due.astimezone(z).day}
    for i in range(0, 800):
        cand = datetime.combine(base.date() + timedelta(days=i), datetime.min.time()).replace(hour=h, minute=m, tzinfo=z)
        if _matches(rule, cand) and cand.astimezone(UTC) > max(due, after):
            return cand.astimezone(UTC)
    raise ValueError("no next occurrence")


def to_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


CHANNELS = ("inapp", "telegram", "slack", "email", "push")


def strict_sender_auth(msg, sender: str, authserv_id: str = "") -> bool:
    """Positive proof that `sender` really sent this mail: the topmost Authentication-Results header (the receiving
    topmost one whose authserv-id equals the configured one; with none configured nothing is trusted) must show a pass aligned with the
    sender's domain, and no failure. Missing, ambiguous or mismatched results are refused."""
    heads = [" ".join(str(h).split()).lower() for h in msg.get_all("Authentication-Results", [])]
    trusted = authserv_id.strip().lower()
    if not trusted:  # fail closed: without a configured id any Authentication-Results header could be forged
        return False
    heads = [h for h in heads if h.split(";")[0].strip() == trusted]
    if not heads or "@" not in sender:
        return False
    head = heads[0]
    dom = sender.rsplit("@", 1)[1].lower()

    def aligned(d):
        d = d.strip("<>;").lower()
        return bool(d) and (d == dom or dom.endswith("." + d) or d.endswith("." + dom))
    res = re.findall(r"\b(dkim|spf|dmarc)=(\w+)([^;]*)", head)
    if any(v != "pass" for _, v, _ in res):
        return False
    for method, _, props in res:
        key = {"dkim": r"header\.d=(\S+)", "spf": r"smtp\.mailfrom=(?:[^@\s]*@)?(\S+)", "dmarc": r"header\.from=(\S+)"}[method]
        if (m := re.search(key, props)) and aligned(m.group(1)):
            return True
    return False


def send_email(mail: dict, to: list[str], subject: str, text: str):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = " ".join(subject.split())[:100], mail.get("username", ""), ", ".join(to)
    msg.set_content(text)
    with smtplib.SMTP(mail["smtp_host"], int(mail.get("smtp_port", 587)), timeout=20) as s:
        s.starttls()
        s.login(mail["username"], mail["password"])
        s.send_message(msg)


def _send_channel(state, ch, r, text, send_telegram, send_slack, mail, subject=None) -> bool:
    maps = state.repo.mappings(r["user_id"])
    slack_ids = [x["external_id"].upper() for x in state.repo.q(  # Slack ids are stored lower-cased; the API wants upper
        "SELECT external_id FROM connector_maps WHERE user_id=? AND kind='slack' AND paused=0", r["user_id"])]
    from .service import connector_config
    try:
        if ch == "telegram":
            if not (connector_config(state, "telegram").get("enabled") and send_telegram and maps["telegram"]):
                return False
            ok = False
            for chat_id in maps["telegram"]:
                try:
                    send_telegram(int(chat_id), text)
                    ok = True
                except Exception:
                    log.warning("telegram reminder delivery failed")
            return ok
        if ch == "slack":
            if not (connector_config(state, "slack").get("enabled") and send_slack and slack_ids):
                return False
            ok = False
            for cid in slack_ids:
                try:
                    send_slack(cid, text)
                    ok = True
                except Exception:
                    log.warning("slack reminder delivery failed")
            return ok
        if ch == "push":
            from . import webpush
            return webpush.send_to_user(state, r["user_id"])
        if ch == "email":
            owner = state.repo.get_user(r["user_id"])
            to = [t for t in ([mail.get("notify_to")] if owner["is_admin"] else maps["email"]) if t]
            if not (mail.get("enabled") and mail.get("smtp_host") and to):
                return False
            send_email(mail, to, subject or text, text)
            return True
    except Exception:
        log.warning("%s reminder delivery failed", ch)
    return False  # "inapp" needs no sender


def deliver_due(state, send_telegram=None, send_slack=None) -> int:
    """Claim each due reminder atomically (so a tick can never deliver it twice), then deliver it to its OWNER only.
    Channel order: the reminder's own list, else the owner's `delivery_channels` pref, else (users who never chose)
    the original behaviour: Telegram and email together. With a chosen list the first channel that works wins; if
    none does, the reminder still shows as fired in the app. Recurring reminders move to their next occurrence
    in the owner's timezone and stay pending. Returns count fired."""
    from .service import connector_config
    now_dt = datetime.now(UTC)
    now = to_iso(now_dt)
    n = 0
    mail = connector_config(state, "imap")
    for r in state.repo.due_reminders(now):  # disabled users' reminders stay pending
        prefs = state.repo.prefs(r["user_id"])
        fields = {"delivered_at": now}
        if r["recurrence"]:
            try:
                fields["due_at"] = to_iso(next_occurrence(json.loads(r["recurrence"]), datetime.fromisoformat(r["due_at"]),
                                                          prefs.get("timezone") or "UTC", now_dt))
            except (ValueError, KeyError):
                fields["status"] = "fired"
        else:
            fields["status"] = "fired"
        if not state.repo.claim_reminder(r["user_id"], r["id"], r["due_at"], **fields):
            continue  # another tick got it
        n += 1
        text = f"⏰ Reminder: {r['title'] or 'Elestash item #' + str(r['item_id'])}"
        chosen = json.loads(r["channels"]) if r["channels"] else prefs.get("delivery_channels")
        if not chosen:  # legacy: unchanged for users who never picked channels
            for ch in ("telegram", "email"):
                _send_channel(state, ch, r, text, send_telegram, send_slack, mail)
            continue
        for ch in chosen:
            if ch == "inapp" or _send_channel(state, ch, r, text, send_telegram, send_slack, mail):
                break
    return n


def _digest_text(state, uid, tz, now_dt) -> str | None:
    z = _zone(tz)
    day = now_dt.astimezone(z).replace(hour=0, minute=0, second=0, microsecond=0)
    t0, t1, y0 = (to_iso(d) for d in (day, day + timedelta(days=1), day - timedelta(days=1)))
    rems = state.repo.q("SELECT title, due_at FROM reminders WHERE user_id=? AND status='pending' AND due_at>=? AND due_at<? ORDER BY due_at",
                        uid, t0, t1)
    saved = state.repo.q("SELECT title, body FROM items WHERE user_id=? AND deleted_at IS NULL AND created_at>=? AND created_at<? "
                         "ORDER BY id DESC LIMIT 11", uid, y0, t0)
    if not rems and not saved:
        return None
    out = ["☀️ Your Elestash digest"]
    if rems:
        out.append("Today:")
        out += [f"• {datetime.fromisoformat(r['due_at']).astimezone(z):%H:%M} {r['title'] or 'Reminder'}" for r in rems[:15]]
    if saved:
        out.append("Saved yesterday:")
        out += [f"• {(r['title'] or r['body'] or 'Untitled').strip().splitlines()[0][:80] if (r['title'] or r['body']).strip() else 'Untitled'}"
                for r in saved[:10]]
        if len(saved) > 10:
            out.append("• …and more")
    return "\n".join(out)


def send_digests(state, send_telegram=None, send_slack=None, now_dt=None) -> int:
    """#52: off by default. At the user's chosen local hour (caught up within 3 hours) send one digest per local day,
    claimed atomically in kv so a restart or second tick never repeats it. Chat falls back to email and vice versa."""
    now_dt = now_dt or datetime.now(UTC)
    mail, n = None, 0
    for u in state.repo.q("SELECT id FROM users WHERE disabled=0"):
        uid, prefs = u["id"], state.repo.prefs(u["id"])
        if not prefs.get("digest_enabled"):
            continue
        tz = prefs.get("timezone") or "UTC"
        local = now_dt.astimezone(_zone(tz))
        hour = int(prefs.get("digest_hour", 8))
        if not hour <= local.hour < hour + 3:
            continue
        today = json.dumps(local.date().isoformat())
        seen = state.repo.q1("SELECT value FROM kv WHERE key=?", f"digest:{uid}")
        if seen and seen["value"] == today:
            continue  # already sent today

        def mark():  # False if the user vanished
            return state.repo.n("INSERT INTO kv SELECT ?,? WHERE EXISTS(SELECT 1 FROM users WHERE id=?) "
                                "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value!=excluded.value",
                                f"digest:{uid}", today, uid)
        text = _digest_text(state, uid, tz, now_dt)
        if not text:
            mark()  # nothing to say today; don't recompute every tick
            continue
        from .service import connector_config
        mail = mail or connector_config(state, "imap")
        order = ["email", "telegram", "slack"] if prefs.get("digest_channel") == "email" else ["telegram", "slack", "email"]
        for ch in order:
            if _send_channel(state, ch, {"user_id": uid}, text, send_telegram, send_slack, mail, subject="Your Elestash digest"):
                if mark():  # only after a channel succeeded, so a transient failure retries on the next tick
                    n += 1
                break
    return n


async def scheduler_loop(state, interval=30):
    """Expires items to Trash, fires due reminders and purges trash older than 30 days."""
    while True:
        try:
            try:  # first, so expired items never send reminders; a failure must not stop the other tasks
                await asyncio.to_thread(state.expire_items)
            except Exception:
                log.exception("item expiration failed")
            tg = state.connectors.get("telegram")
            loop = asyncio.get_running_loop()
            send = (lambda uid, t, tg=tg, loop=loop: asyncio.run_coroutine_threadsafe(tg.send(uid, t), loop).result(20)) if tg else None
            sl = state.connectors.get("slack")
            send_sl = (lambda cid, t, sl=sl, loop=loop: asyncio.run_coroutine_threadsafe(sl.send(cid, t), loop).result(20)) if sl else None
            await asyncio.to_thread(deliver_due, state, send, send_sl)
            await asyncio.to_thread(send_digests, state, send, send_sl)
            await asyncio.to_thread(state.purge_trash)
            await asyncio.to_thread(state.repo.purge_expired_auth)
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(interval)
