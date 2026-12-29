"""IMAP intake: off by default. Allowlisted senders only; subject -> title; attachments become linked items."""
import asyncio
import email
import imaplib
import io
import logging
import re
from dataclasses import dataclass, field
from email import policy
from email.utils import parseaddr

from bs4 import BeautifulSoup

from .. import security
from ..chatcmd import try_command
from ..reminders import send_email, strict_sender_auth
from ..service import capture_item, connector_config

log = logging.getLogger("elestash.imap")
SIG_RE = re.compile(r"^(--\s?|—\s*|Sent from my .*|Sent from Mail for .*|Get Outlook for .*|Sent with .*)$", re.I)
QUOTE_START_RE = re.compile(r"^(On .{5,200} wrote:|-{2,}\s*(Original Message|Forwarded message)\s*-{2,}|From:\s.+|_{5,})\s*$", re.I)


@dataclass
class ParsedEmail:
    sender: str
    title: str
    body: str
    attachments: list[tuple[str, str, bytes]] = field(default_factory=list)


def clean_body(text: str) -> str:
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.rstrip()
        if SIG_RE.match(s.strip()) or QUOTE_START_RE.match(s.strip()):
            break  # everything after a signature delimiter / reply header is dropped
        if s.lstrip().startswith(">"):
            continue
        out.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def sender_allowed(msg, allowlist: list[str]) -> bool:
    if len(msg.get_all("From", [])) != 1:  # multiple From headers are a spoofing trick
        return False
    addr = parseaddr(msg.get("From", ""))[1].lower()
    allowed = {a.strip().lower() for a in allowlist if a.strip()}
    if not addr or addr not in allowed:
        return False
    auth = " ".join(msg.get_all("Authentication-Results", [])).lower()  # reject spoofed mail when the MTA says so
    return not re.search(r"\b(dkim|spf|dmarc)=fail\b", auth)


def parse_email(raw: bytes | email.message.Message, allowlist: list[str]) -> ParsedEmail | None:
    """Returns None if the sender is not on the allowlist."""
    msg = raw if isinstance(raw, email.message.Message) else email.message_from_bytes(raw, policy=policy.default)
    if not sender_allowed(msg, allowlist):
        return None
    try:
        plain = msg.get_body(preferencelist=("plain",))
        if plain:
            body = plain.get_content()
        else:
            html = msg.get_body(preferencelist=("html",))
            body = BeautifulSoup(html.get_content(), "lxml").get_text("\n") if html else ""
    except (LookupError, ValueError, UnicodeError):  # undecodable charset / bad transfer encoding
        body = ""
    atts = []
    for part in msg.iter_attachments():
        data = part.get_payload(decode=True)
        if data and part.get_filename():
            atts.append((part.get_filename(), part.get_content_type(), data))
    return ParsedEmail(parseaddr(msg["From"])[1].lower(), (msg.get("Subject") or "").strip(), clean_body(body), atts)


def ingest(state, raw: bytes) -> list[int] | None:
    """Capture one email into the library of the user mapped to its sender (body item + one linked item per
    attachment). Returns item ids, or None if the sender is unmapped/disabled or fails the checks."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    sender = parseaddr(msg.get("From", ""))[1].lower()
    owner = state.repo.mapped_user("email", sender) if sender else None
    p = parse_email(msg, [sender]) if owner else None
    if not p:
        return None
    uid = owner["id"]
    # Reminder commands (and replies to a pending question) run only on positively authenticated mail.
    strict = strict_sender_auth(msg, sender, connector_config(state, "imap").get("authserv_id", ""))
    reply = try_command(state, uid, "email", p.body or p.title or "", allow_reminders=strict) if not p.attachments else None
    if reply:
        if strict:  # reply only to the verified sender, never to a header-supplied address
            mail = connector_config(state, "imap")
            try:
                if mail.get("enabled") and mail.get("smtp_host"):
                    send_email(mail, [sender], "Elestash", reply)
            except Exception:
                log.warning("email reply failed")
        return []  # a command or follow-up, not something to stash
    main = capture_item(state, uid, text=p.body, title=p.title or "(no subject)", source="email", kind="note" if p.body else None) \
        if (p.body or p.title) else None
    ids = [main["id"]] if main else []
    for name, mime, data in p.attachments:
        try:
            it = capture_item(state, uid, files=[(name, mime, io.BytesIO(data))], source="email",
                              parent_id=main["id"] if main else None)
            ids.append(it["id"])
        except (security.UploadError, ValueError) as e:
            log.info("skipped attachment: %s", e)
    return ids


def poll_once(state) -> int:
    cfg = connector_config(state, "imap")
    n = 0
    M = imaplib.IMAP4_SSL(cfg["host"], int(cfg["port"]), timeout=30)
    try:
        M.login(cfg["username"], cfg["password"])
        M.select(cfg["folder"] or "INBOX")
        _, data = M.search(None, "UNSEEN")
        for num in data[0].split():
            max_bytes = (state.settings.max_upload_mb + 10) * 1024 * 1024
            _, meta = M.fetch(num, "(RFC822.SIZE)")
            m = re.search(rb"RFC822\.SIZE (\d+)", b" ".join(x if isinstance(x, bytes) else x[0] for x in meta if x))
            if m and int(m.group(1)) > max_bytes:
                log.info("skipped oversized message")
                M.store(num, "+FLAGS", "\\Seen")
                continue
            _, parts = M.fetch(num, "(BODY.PEEK[])")
            raw = parts[0][1] if parts and isinstance(parts[0], tuple) and len(parts[0]) > 1 else None
            if raw and ingest(state, raw) is not None:
                n += 1
            M.store(num, "+FLAGS", "\\Seen")  # disallowed senders are marked seen too, never captured
    finally:
        try:
            M.logout()
        except Exception:
            pass
    return n


class ImapConnector:
    name = "imap"

    def __init__(self, state):
        self.state, self.task = state, None

    async def start(self):
        self.task = asyncio.create_task(self._loop())

    async def stop(self):
        if self.task:
            self.task.cancel()

    async def _loop(self):
        while True:
            cfg = connector_config(self.state, "imap")  # re-read each cycle so settings changes apply live
            if cfg["enabled"] and cfg["host"] and self.state.repo.has_mappings("email"):
                try:
                    await asyncio.to_thread(poll_once, self.state)
                except Exception as e:
                    log.warning("IMAP poll failed: %s", type(e).__name__)
            await asyncio.sleep(max(30, int(cfg["poll_seconds"])))
