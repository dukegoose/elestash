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
    addr = parseaddr(msg.get("From", ""))[1].lower()
    allowed = {a.strip().lower() for a in allowlist if a.strip()}
    if not addr or addr not in allowed:
        return False
    auth = " ".join(msg.get_all("Authentication-Results", [])).lower()  # reject spoofed mail when the MTA says so
    return not re.search(r"\b(dkim|spf|dmarc)=fail\b", auth)


def parse_email(raw: bytes, allowlist: list[str]) -> ParsedEmail | None:
    """Returns None if the sender is not on the allowlist."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    if not sender_allowed(msg, allowlist):
        return None
    plain = msg.get_body(preferencelist=("plain",))
    if plain:
        body = plain.get_content()
    else:
        html = msg.get_body(preferencelist=("html",))
        body = BeautifulSoup(html.get_content(), "lxml").get_text("\n") if html else ""
    atts = []
    for part in msg.iter_attachments():
        data = part.get_payload(decode=True)
        if data and part.get_filename():
            atts.append((part.get_filename(), part.get_content_type(), data))
    return ParsedEmail(parseaddr(msg["From"])[1].lower(), (msg.get("Subject") or "").strip(), clean_body(body), atts)


def ingest(state, raw: bytes) -> list[int] | None:
    """Capture one email into the library of the user mapped to its sender (body item + one linked item per
    attachment). Returns item ids, or None if the sender is unmapped/disabled or fails the checks."""
    sender = parseaddr(email.message_from_bytes(raw, policy=policy.default).get("From", ""))[1].lower()
    owner = state.repo.mapped_user("email", sender) if sender else None
    p = parse_email(raw, [sender]) if owner else None
    if not p:
        return None
    uid = owner["id"]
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
    M = imaplib.IMAP4_SSL(cfg["host"], int(cfg["port"]))
    try:
        M.login(cfg["username"], cfg["password"])
        M.select(cfg["folder"] or "INBOX")
        _, data = M.search(None, "UNSEEN")
        for num in data[0].split():
            _, parts = M.fetch(num, "(BODY.PEEK[])")
            raw = parts[0][1]
            if ingest(state, raw) is not None:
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
