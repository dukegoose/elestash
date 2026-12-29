import asyncio
from email.message import EmailMessage

import pytest

from backend.connectors import imap_intake
from backend.connectors.telegram_bot import TelegramConnector
from backend.service import save_connector_config

from .conftest import tagnames

ALLOW = ["me@example.com"]


def mail(frm="Me <me@example.com>", subject="Buy ticket", body="Book the train.", attachments=(), extra=None):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "capture@home.lan", subject
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(body)
    for name, mime, data in attachments:
        maj, mino = mime.split("/")
        m.add_attachment(data, maintype=maj, subtype=mino, filename=name)
    return m.as_bytes()


def test_email_subject_title_and_body():
    p = imap_intake.parse_email(mail(), ALLOW)
    assert (p.title, p.body, p.sender) == ("Buy ticket", "Book the train.", "me@example.com")


def test_email_signature_and_quoted_reply_stripped():
    body = ("Check this out.\n\n> old quoted text\n> more quoted\n\nSecond paragraph.\n\n"
            "On Mon, Dec 28, 2026 at 9:00 AM Bob <bob@x.com> wrote:\n> hi\n\nafter-reply junk\n")
    assert imap_intake.parse_email(mail(body=body), ALLOW).body == "Check this out.\n\nSecond paragraph."
    sig = "Remember the milk\n\n-- \nStephen\nhttps://sig.example"
    assert imap_intake.parse_email(mail(body=sig), ALLOW).body == "Remember the milk"
    assert imap_intake.parse_email(mail(body="Note this\n\nSent from my iPhone"), ALLOW).body == "Note this"
    assert imap_intake.parse_email(mail(body="Fwd note\n-----Original Message-----\nFrom: x\nstuff"), ALLOW).body == "Fwd note"


def test_email_sender_allowlist():
    assert imap_intake.parse_email(mail(frm="Evil <evil@bad.com>"), ALLOW) is None
    assert imap_intake.parse_email(mail(frm="ME@EXAMPLE.COM"), ALLOW) is not None  # case-insensitive
    assert imap_intake.parse_email(mail(frm="x@example.com.evil.io"), ALLOW) is None
    assert imap_intake.parse_email(mail(), []) is None
    assert imap_intake.parse_email(mail(extra={"Authentication-Results": "mx; dkim=fail; spf=pass"}), ALLOW) is None


def test_email_html_only_fallback():
    m = EmailMessage()
    m["From"], m["Subject"] = "me@example.com", "H"
    m.set_content("<p>Hello <b>world</b></p>", subtype="html")
    assert "Hello" in imap_intake.parse_email(m.as_bytes(), ALLOW).body


def test_email_ingest_splits_attachments(state, client):
    raw = mail(body="See attached #receipts", attachments=[("photo.png", "image/png", b"PNGDATA"), ("evil.exe", "application/x-msdownload", b"MZ"),
                                                          ("memo.txt", "text/plain", b"memo words")])
    state.repo.set_mappings(1, "email", ALLOW)
    ids = imap_intake.ingest(state, raw)
    assert len(ids) == 3  # body + png + txt; .exe skipped
    from backend.worker import process_item
    for i in ids:
        process_item(state, i)
    main, img, txt = (state.repo.get_item(1, i) for i in ids)
    assert main["title"] == "Buy ticket" and tagnames(main) >= {"email", "note", "receipts"}
    assert img["parent_id"] == main["id"] and tagnames(img) == {"email", "image"}
    assert txt["parent_id"] == main["id"] and "memo words" in txt["content"]
    assert imap_intake.ingest(state, mail(frm="evil@bad.com")) is None
    assert len(client.get("/api/v1/items?source=email").json()["items"]) == 3  # nothing captured for the rejected one


# ---------- Telegram ----------
class FakeTG:
    def __init__(self):
        self.sent, self.files = [], {"f1": ("pic.jpg", b"JPG"), "v1": ("voice.oga", b"OGG")}

    async def api(self, method, **p):
        assert method == "sendMessage"
        self.sent.append(p["text"])

    async def download(self, fid):
        return self.files[fid]


@pytest.fixture
def tg(state, client):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "123:abc", "confirm": True})
    state.repo.set_mappings(1, "telegram", ["42"])  # admin = user 1
    fake = FakeTG()
    bot = TelegramConnector(state, client=fake)
    bot.fake = fake
    return bot


def upd(text=None, uid=42, **extra):
    m = {"from": {"id": uid}, "chat": {"id": uid}, **extra}
    if text is not None:
        m["text"] = text
    return {"update_id": 1, "message": m}


def test_telegram_allowlist(tg, state, client):
    assert asyncio.run(tg.handle_update(upd("hello", uid=666))) is None
    assert tg.fake.sent == [] and client.get("/api/v1/items").json()["items"] == []
    assert asyncio.run(tg.handle_update(upd("/help", uid=666))) is None


def test_telegram_commands(tg, client):
    assert "/stop" in asyncio.run(tg.handle_update(upd("/help")))
    assert "Paused" in asyncio.run(tg.handle_update(upd("/stop")))
    assert "Paused" in asyncio.run(tg.handle_update(upd("note while paused")))
    assert client.get("/api/v1/items").json()["items"] == []
    assert "Elestash is on" in asyncio.run(tg.handle_update(upd("/start")))
    asyncio.run(tg.handle_update(upd("saved now")))
    assert [i["body"] for i in client.get("/api/v1/items").json()["items"]] == ["saved now"]
    assert asyncio.run(tg.handle_update(upd("/help@my_bot")))


def test_telegram_text_link_and_tags(tg, client):
    r = asyncio.run(tg.handle_update(upd("pick up parcel #errands")))
    assert r.startswith("Saved")
    asyncio.run(tg.handle_update(upd("https://example.org/article")))
    items = client.get("/api/v1/items").json()["items"]
    link, note = items[0], items[1]
    assert tagnames(note) == {"telegram", "note", "errands"}
    assert link["kind"] == "link" and link["url"] == "https://example.org/article" and "telegram" in tagnames(link)


def test_telegram_confirmation_optional(tg, state):
    save_connector_config(state, "telegram", {"confirm": False})
    assert asyncio.run(tg.handle_update(upd("quiet"))) is None
    assert tg.fake.sent == []


def test_telegram_media(tg, client):
    asyncio.run(tg.handle_update(upd(photo=[{"file_id": "f1", "file_size": 10}, {"file_id": "f1", "file_size": 99}], caption="look #pic")))
    asyncio.run(tg.handle_update(upd(voice={"file_id": "v1"})))
    items = {i["kind"]: i for i in client.get("/api/v1/items").json()["items"]}
    assert tagnames(items["image"]) == {"telegram", "image", "pic"} and items["image"]["body"] == "look #pic"
    assert tagnames(items["voice"]) == {"telegram", "voice"} and items["voice"]["assets"][0]["filename"] == "voice.oga"


def test_email_multiple_from_headers_rejected():
    raw = mail()
    dup = b"From: Evil <evil@bad.com>\r\n" + raw
    assert imap_intake.parse_email(dup, ALLOW) is None
    assert imap_intake.parse_email(raw, ALLOW) is not None


def test_email_undecodable_body_does_not_crash():
    raw = (b"From: me@example.com\r\nSubject: s\r\nContent-Type: text/plain; charset=nonsense-xyz\r\n"
           b"Content-Transfer-Encoding: base64\r\n\r\n!!!notbase64\xff\r\n")
    p = imap_intake.parse_email(raw, ALLOW)
    assert p is not None and p.title == "s"


def test_poll_skips_oversized_and_malformed(state, monkeypatch):
    save_connector_config(state, "imap", {"enabled": True, "host": "h", "port": 993, "username": "u", "password": "p"})
    fetched = []

    class FakeIMAP:
        def __init__(self, *a, **kw):
            assert kw.get("timeout") == 30

        def login(self, *a): pass
        def select(self, *a): pass
        def logout(self): pass
        def search(self, *a): return "OK", [b"1 2"]
        def store(self, *a): pass

        def fetch(self, num, what):
            if "SIZE" in what:
                return "OK", [b"%s (RFC822.SIZE %d)" % (num, 10**9 if num == b"1" else 100)]
            fetched.append(num)
            return "OK", [b")"]  # malformed: no tuple

    monkeypatch.setattr(imap_intake.imaplib, "IMAP4_SSL", FakeIMAP)
    assert imap_intake.poll_once(state) == 0
    assert fetched == [b"2"]
