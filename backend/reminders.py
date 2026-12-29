"""Plain-language reminder parsing + due-reminder delivery."""
import asyncio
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


def parse_when(text: str, now: datetime | None = None, tz: str = "UTC") -> datetime | None:
    """Parse presets and plain language; returns an aware UTC datetime, or None if not understood."""
    try:
        return _parse_when(text, now, tz)
    except OverflowError:  # absurdly large relative interval
        return None


def _parse_when(text: str, now: datetime | None, tz: str) -> datetime | None:
    try:
        z = ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        z = UTC
    now = (now or datetime.now(UTC)).astimezone(z)
    t = text.strip().lower()
    clock = _clock(t)

    def at(d: datetime, default=(9, 0)):
        h, m = clock or default
        return d.replace(hour=h, minute=m, second=0, microsecond=0)

    day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    r = None
    if iso := re.search(r"\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?", t):
        try:
            r = datetime.fromisoformat(iso.group(0)).replace(tzinfo=z)
            if len(iso.group(0)) == 10:
                r = at(r)
        except ValueError:
            return None
    elif m := re.search(r"\bin\s+(?:an?|(\d+))\s*(minute|min|hour|hr|day|week)s?\b", t):
        r = now + timedelta(seconds=int(m.group(1) or 1) * UNITS[m.group(2)])
    elif "later today" in t:
        r = now + timedelta(hours=3)
    elif "tonight" in t or "this evening" in t:
        r = at(day0, (20, 0))
    elif "tomorrow" in t:
        d = day0 + timedelta(days=1)
        r = at(d, (8, 0) if "morning" in t else (18, 0) if "evening" in t else (9, 0))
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
    return r.astimezone(UTC) if r else None


def to_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def deliver_due(state, send_telegram=None) -> int:
    """Mark due reminders 'fired' and push them via enabled channels. Each reminder goes only to its OWNER:
    their mapped Telegram ids, and email only to an address that belongs to them (for the administrator the
    configured notify address; for anyone else their mapped email address). Returns count fired."""
    from .service import connector_config
    now = to_iso(datetime.now(UTC))
    due = state.repo.due_reminders(now)  # disabled users' reminders stay pending
    tg, mail = connector_config(state, "telegram"), connector_config(state, "imap")
    for r in due:
        text = f"⏰ Reminder: {r['title'] or 'Elestash item #' + str(r['item_id'])}"
        owner = state.repo.get_user(r["user_id"])
        maps = state.repo.mappings(r["user_id"])
        if tg.get("enabled") and send_telegram:
            for chat_id in maps["telegram"]:
                try:
                    send_telegram(int(chat_id), text)
                except Exception:
                    log.warning("telegram reminder delivery failed")
        to = [mail.get("notify_to")] if owner["is_admin"] else maps["email"]
        if mail.get("enabled") and mail.get("smtp_host") and any(to):
            try:
                msg = EmailMessage()
                msg["Subject"], msg["From"], msg["To"] = text.replace("\r", " ").replace("\n", " "), mail.get("username", ""), ", ".join(t for t in to if t)
                msg.set_content(text)
                with smtplib.SMTP(mail["smtp_host"], int(mail.get("smtp_port", 587)), timeout=20) as s:
                    s.starttls()
                    s.login(mail["username"], mail["password"])
                    s.send_message(msg)
            except Exception:
                log.warning("email reminder delivery failed")
        state.repo.update_reminder(r["user_id"], r["id"], status="fired", delivered_at=now)
    return len(due)


async def scheduler_loop(state, interval=30):
    """Fires due reminders and purges trash older than 30 days."""
    while True:
        try:
            tg = state.connectors.get("telegram")
            send = (lambda uid, t: asyncio.run_coroutine_threadsafe(tg.send(uid, t), loop).result(20)) if tg else None
            loop = asyncio.get_running_loop()
            await asyncio.to_thread(deliver_due, state, send)
            await asyncio.to_thread(state.purge_trash)
            await asyncio.to_thread(state.repo.purge_expired_auth)
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(interval)
