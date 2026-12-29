import base64
import json
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from fastapi.testclient import TestClient

from backend import chatcmd, db as dbm, reminders, security, webpush
from backend.connectors import imap_intake
from backend.reminders import deliver_due, send_digests, to_iso
from backend.security import hash_password
from backend.service import save_connector_config

from .conftest import PW


def b64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _pubkey(sub=None):
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(*webpush.RAW_POINT)
    return {"endpoint": "https://push.example.net/s/abc", "keys": {"p256dh": webpush.b64u(pub), "auth": webpush.b64u(b"0123456789abcdef")}}


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34"])


def test_rfc8291_vector():
    body = webpush.encrypt_payload(
        b"When I grow up, I want to be a watermelon",
        b64("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
        b64("BTBZMqHH6r4Tts7J_aSIgg"),
        salt=b64("DGv6ra1nlYgDCS1FRnbzlw"),
        eph=ec.derive_private_key(int.from_bytes(b64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1()))
    assert webpush.b64u(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A"
                                  "_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_vapid_header_verifies(state):
    h = webpush.vapid_header(state, "https://push.example.net/s/abc")
    tok, key = h.removeprefix("vapid t=").split(", k=")
    head, claims, sig = tok.split(".")
    c = json.loads(b64(claims))
    assert c["aud"] == "https://push.example.net" and c["exp"] - datetime.now(UTC).timestamp() <= 86400
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64(key))
    raw = b64(sig)
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{claims}".encode(), ec.ECDSA(__import__("cryptography.hazmat.primitives.hashes", fromlist=["x"]).SHA256()))
    assert state.repo.kv_get("vapid")["private"] != ""  # stored encrypted, not raw
    assert webpush.vapid_header(state, "https://push.example.net/x").endswith(key)  # stable key


@pytest.fixture
def bob(app, state):
    state.repo.create_user("bob", hash_password(PW), False)
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    return c


def test_subscription_routes_and_isolation(client, bob, state, monkeypatch):
    sub = _pubkey()
    assert client.get("/api/v1/push/vapid").json()["key"]
    r = client.post("/api/v1/push/subscriptions", json=sub)
    assert r.status_code == 201
    sid = r.json()["id"]
    assert bob.post("/api/v1/push/subscriptions", json=sub).status_code == 409  # endpoint already owned by someone else
    assert bob.get("/api/v1/push/subscriptions").json()["subscriptions"] == []
    assert bob.delete(f"/api/v1/push/subscriptions/{sid}").status_code == 404
    assert client.delete(f"/api/v1/push/subscriptions/{sid}").status_code == 200
    # SSRF / scheme / shape
    assert client.post("/api/v1/push/subscriptions", json={**sub, "endpoint": "http://push.example.net/x"}).status_code == 422
    assert client.post("/api/v1/push/subscriptions", json={**sub, "endpoint": "https://push.example.net:8443/x"}).status_code == 422
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["10.0.0.5"])
    assert client.post("/api/v1/push/subscriptions", json={**sub, "endpoint": "https://evil.test/x"}).status_code == 422
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34"])
    assert client.post("/api/v1/push/subscriptions", json={**sub, "keys": {"p256dh": "AAAA", "auth": "AAAA"}}).status_code == 422
    for i in range(webpush.MAX_SUBS):
        assert client.post("/api/v1/push/subscriptions", json={**sub, "endpoint": f"https://push.example.net/{i}"}).status_code == 201
    assert client.post("/api/v1/push/subscriptions", json={**sub, "endpoint": "https://push.example.net/over"}).status_code == 422


def _add(state, uid=1, endpoint="https://push.example.net/s/abc"):
    s = _pubkey()
    return state.repo.add_push_sub(uid, endpoint, s["keys"]["p256dh"], s["keys"]["auth"], "ua")


def test_send_pins_ip_no_redirect_and_prunes(state, client):
    _add(state)
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(410)
    assert webpush.send_to_user(state, 1, transport=httpx.MockTransport(handler)) is False
    r = seen[0]
    assert r.url.host == "93.184.216.34" and r.headers["host"] == "push.example.net"
    assert r.headers["content-encoding"] == "aes128gcm" and r.headers["authorization"].startswith("vapid t=")
    assert state.repo.list_push_subs(1) == []  # 410 -> removed
    _add(state)
    assert webpush.send_to_user(state, 1, transport=httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://x/"}))) is False
    assert len(state.repo.list_push_subs(1)) == 1  # redirect not followed, not treated as success
    assert webpush.send_to_user(state, 1, transport=httpx.MockTransport(lambda r: httpx.Response(201))) is True


def test_send_rechecks_dns_rebinding(state, client, monkeypatch):
    _add(state)
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["169.254.169.254"])
    called = []
    assert webpush.send_to_user(state, 1, transport=httpx.MockTransport(lambda r: called.append(r) or httpx.Response(201))) is False
    assert not called


def test_deliver_due_push_then_fallback(state, client, monkeypatch):
    state.repo.set_prefs(1, {"delivery_channels": ["push", "telegram"]})
    got = []
    monkeypatch.setattr(webpush, "send_to_user", lambda st, uid, **k: False)
    save_connector_config(state, "telegram", {"enabled": True})
    state.repo.set_mappings(1, "telegram", ["5"])
    state.repo.create_reminder(1, "water plants", to_iso(datetime.now(UTC) - timedelta(minutes=1)))
    deliver_due(state, lambda cid, t: got.append(t))
    assert got and "water plants" in got[0]
    monkeypatch.setattr(webpush, "send_to_user", lambda st, uid, **k: got.append("PUSH") or True)
    got.clear()
    state.repo.create_reminder(1, "again", to_iso(datetime.now(UTC) - timedelta(minutes=1)))
    deliver_due(state, lambda cid, t: got.append(t))
    assert got == ["PUSH"]  # first working channel wins


def test_push_payload_is_minimal(state):
    assert b"water" not in webpush.PAYLOAD and b"title" in webpush.PAYLOAD


def test_manage_reminders_by_chat(state, client, bob):
    uid_b = state.repo.q1("SELECT id FROM users WHERE username='bob'")["id"]
    now = datetime.now(UTC)
    a = state.repo.create_reminder(1, "call Sam", to_iso(now + timedelta(days=1)))
    b = state.repo.create_reminder(uid_b, "bobs secret", to_iso(now + timedelta(days=1)))
    out = chatcmd.try_command(state, 1, "telegram", "list reminders")
    assert "call Sam" in out and f"#{a}" in out and "bobs secret" not in out
    assert "No such" in chatcmd.try_command(state, 1, "telegram", f"cancel {b}")
    assert state.repo.get_reminder(uid_b, b)
    out = chatcmd.try_command(state, 1, "telegram", f"move {a} to tomorrow 5pm")
    assert "Moved" in out and state.repo.get_reminder(1, a)["due_at"] != to_iso(now + timedelta(days=1))
    assert "No such" in chatcmd.try_command(state, 1, "telegram", f"move {b} to tomorrow 5pm")
    assert "Cancelled" in chatcmd.try_command(state, 1, "telegram", f"cancel {a}")
    assert state.repo.get_reminder(1, a) is None
    assert "No upcoming" in chatcmd.try_command(state, 1, "telegram", "list reminders")


def _mail(auth, body):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "a@example.com", "me@x", "hi"
    for a in auth:
        m["Authentication-Results"] = a
    m.set_content(body)
    return m.as_bytes()


def test_email_manage_replies_only_to_verified_sender(state, client, monkeypatch):
    state.repo.set_mappings(1, "email", ["a@example.com"])
    state.repo.create_reminder(1, "call Sam", to_iso(datetime.now(UTC) + timedelta(days=1)))
    sent = []
    monkeypatch.setattr(imap_intake, "send_email", lambda mail, to, subject, text: sent.append((to, text)))
    save_connector_config(state, "imap", {"authserv_id": "mx.test", "enabled": True, "smtp_host": "h", "username": "u", "password": "p"})
    imap_intake.ingest(state, _mail([], "list reminders"))  # unauthenticated: no command, no reply
    assert sent == [] and state.repo.q1("SELECT 1 x FROM items WHERE body LIKE '%list reminders%'")
    imap_intake.ingest(state, _mail(["mx.test; dkim=pass header.d=example.com"], "list reminders"))
    assert sent and sent[0][0] == ["a@example.com"] and "call Sam" in sent[0][1]


def test_digest_once_per_day_with_fallback(state, client, monkeypatch):
    sent, mails = [], []
    monkeypatch.setattr(reminders, "send_email", lambda mail, to, subject, text: mails.append((subject, text)))
    save_connector_config(state, "telegram", {"enabled": True})
    save_connector_config(state, "imap", {"enabled": True, "smtp_host": "h", "username": "u", "password": "p", "notify_to": "me@x"})
    state.repo.set_mappings(1, "telegram", ["5"])
    now = datetime.now(UTC)
    state.repo.create_item(1, title="saved yesterday", kind="note", source="api", status="ready")
    state.repo.x("UPDATE items SET created_at=?", to_iso(now - timedelta(days=1)))
    state.repo.create_reminder(1, "dentist", to_iso(now))
    state.repo.create_reminder(1, "tomorrow thing", to_iso(now + timedelta(days=1)))
    assert send_digests(state, lambda c, t: sent.append(t), None, now) == 0  # off by default
    state.repo.set_prefs(1, {"digest_enabled": True, "digest_hour": now.hour, "digest_channel": "chat", "timezone": "UTC"})
    assert send_digests(state, lambda c, t: sent.append(t), None, now) == 1
    assert "dentist" in sent[0] and "saved yesterday" in sent[0]
    assert send_digests(state, lambda c, t: sent.append(t), None, now) == 0  # idempotent
    nxt = now + timedelta(days=1)
    state.repo.set_prefs(1, {"digest_enabled": True, "digest_hour": nxt.hour, "digest_channel": "chat", "timezone": "UTC"})

    def boom(c, t):
        raise RuntimeError
    assert send_digests(state, boom, None, nxt) == 1 and mails  # chat failed -> email fallback
    assert state.repo.prefs(1)["digest_hour"] == nxt.hour


def test_digest_prefs_validation(client):
    assert client.put("/api/v1/settings", json={"digest_hour": 24}).status_code == 422
    assert client.put("/api/v1/settings", json={"digest_channel": "pager"}).status_code == 422
    r = client.put("/api/v1/settings", json={"digest_enabled": True, "digest_hour": 7, "digest_channel": "email"}).json()
    assert (r["digest_enabled"], r["digest_hour"], r["digest_channel"]) == (True, 7, "email")
    assert client.get("/api/v1/settings").json()["digest_enabled"] is True


def test_v9_to_v10_migration_and_cascade(tmp_path, state, client):
    p = tmp_path / "m.db"
    r = dbm.Repo(p)
    r.conn.execute("DROP TABLE push_subscriptions")
    r.conn.execute("PRAGMA user_version=9")
    r.conn.commit()
    r.conn.close()
    r2 = dbm.Repo(p)
    assert r2.conn.execute("SELECT count(*) FROM push_subscriptions").fetchone()[0] == 0
    assert list(tmp_path.glob("*pre-v10*"))
    _add(state, 1)
    state.repo.create_user("carl", "x", False)
    cid = state.repo.q1("SELECT id FROM users WHERE username='carl'")["id"]
    _add(state, cid, "https://push.example.net/carl")
    state.remove_user(cid)
    assert state.repo.q("SELECT 1 FROM push_subscriptions WHERE user_id=?", cid) == []


def _vapid_sub(state):
    h = webpush.vapid_header(state, "https://push.example.net/s/abc")
    claims = h.removeprefix("vapid t=").split(", k=")[0].split(".")[1]
    return json.loads(b64(claims))["sub"]


def test_vapid_subject_empty_falls_back_to_default(state, monkeypatch):
    for value in ("", "   "):
        monkeypatch.setenv("ELESTASH_VAPID_SUBJECT", value)
        assert _vapid_sub(state) == "mailto:admin@example.com"
    monkeypatch.delenv("ELESTASH_VAPID_SUBJECT")
    assert _vapid_sub(state) == "mailto:admin@example.com"
    monkeypatch.setenv("ELESTASH_VAPID_SUBJECT", "mailto:me@example.org")
    assert _vapid_sub(state) == "mailto:me@example.org"
