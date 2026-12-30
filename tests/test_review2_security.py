import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

from backend import security
from backend.connectors.telegram_bot import TelegramConnector
from backend.main import create_app
from backend.service import save_connector_config
from tests.conftest import PW, FakeEmbedder, FakeTranscriber, make_settings, setup_admin

TOKEN = "123456:SECRETBOTTOKEN"


def test_chunked_upload_over_limit_is_413(client):
    big = 7 * 1024 * 1024  # cap is (1 + 5) MiB in tests

    def gen():  # generator body => chunked transfer-encoding, no Content-Length
        for _ in range(7):
            yield b"x" * (1024 * 1024)
    r = client.post("/api/v1/capture", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json() == {"detail": "request body too large"}
    r = client.post("/api/v1/capture", content=b"x" * big, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_small_body_still_ok(client):
    assert client.post("/api/v1/capture", json={"text": "hello"}).status_code in (200, 201)


def _app(tmp_path, **kw):
    return TestClient(create_app(make_settings(tmp_path, **kw), embedder=FakeEmbedder(), transcriber=FakeTranscriber()),
                      base_url="http://testserver")


def test_https_direct_sets_secure_and_hsts(tmp_path):
    c = TestClient(create_app(make_settings(tmp_path), embedder=FakeEmbedder(), transcriber=FakeTranscriber()), base_url="https://testserver")
    r = setup_admin(c)
    assert "secure" in r.headers["set-cookie"].lower()
    assert "max-age=31536000" in r.headers["strict-transport-security"]


def test_http_has_no_hsts_or_secure(tmp_path):
    r = setup_admin(_app(tmp_path))
    assert "secure" not in r.headers["set-cookie"].lower() and "strict-transport-security" not in r.headers


def test_is_https_scope_rules():
    from backend.deps import is_https
    cfg = make_settings(__import__("pathlib").Path("/tmp/x"), trusted_proxies="10.0.0.0/8")

    def sc(peer, proto, scheme="http"):
        return {"scheme": scheme, "client": (peer, 1), "headers": [(b"x-forwarded-proto", proto)] if proto else []}
    assert is_https(sc("10.1.2.3", b"HTTPS, http"), cfg)
    assert not is_https(sc("8.8.8.8", b"https"), cfg)  # untrusted peer: header ignored
    assert not is_https(sc("10.1.2.3", b"http"), cfg)
    assert not is_https(sc("10.1.2.3", None), cfg)
    assert is_https(sc("8.8.8.8", None, "https"), cfg)


def test_login_counts_before_verify_and_ip_not_reset(client, state):
    anon = TestClient(client.app)
    for _ in range(3):
        assert anon.post("/api/v1/auth/login", json={"username": "ghost", "password": "x" * 12}).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"username": "admin", "password": PW}).status_code == 200
    assert len(state.limiter._f["ip:testclient"]) == 3  # the 3 stuffing failures survive; only the valid login's own count is refunded
    assert "user:admin" not in state.limiter._f  # user key is reset on success


def test_login_fail_recorded_before_verify(anon, state, monkeypatch):
    seen = []
    monkeypatch.setattr(security, "verify_password", lambda h, p: seen.append(len(state.limiter._f.get("user:bob", ()))) or False)
    anon.post("/api/v1/auth/login", json={"username": "bob", "password": "x" * 12})
    assert seen == [1]


def test_rate_limit_ip_ipv6_64():
    assert security.rate_limit_ip("2001:db8:1:2:aaaa:bbbb:cccc:dddd") == "2001:db8:1:2::/64"
    assert security.rate_limit_ip("2001:db8:1:2::1") == security.rate_limit_ip("2001:db8:1:2:ffff::9")
    assert security.rate_limit_ip("203.0.113.9") == "203.0.113.9"


def test_eviction_prefers_unblocked():
    rl = security.RateLimiter(2, 300)
    rl.max_keys = 3
    rl.fail("locked"); rl.fail("locked")
    rl.fail("a"); rl.fail("b")
    rl.fail("c")  # full: must evict "a", not "locked"
    assert rl.blocked("locked") and "a" not in rl._f and "c" in rl._f


def test_telegram_capture_error_log_has_no_token(state, client, caplog, monkeypatch):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": TOKEN, "confirm": True})
    state.repo.set_mappings(1, "telegram", ["42"])

    class Fake:
        async def api(self, method, **p):
            pass

        async def download(self, fid):
            raise RuntimeError(f"GET https://api.telegram.org/bot{TOKEN}/getFile failed")
    bot = TelegramConnector(state, client=Fake())
    u = {"update_id": 1, "message": {"from": {"id": 42}, "chat": {"id": 42}, "photo": [{"file_id": "f"}], "text": "hi"}}
    with caplog.at_level(logging.DEBUG):
        asyncio.run(bot.handle_update(u))
    assert "telegram capture failed" in caplog.text and TOKEN not in caplog.text and "SECRETBOT" not in caplog.text


def test_ai_ask_rate_limited(client):
    for _ in range(20):
        assert client.post("/api/v1/ai/ask", json={"question": "hi"}).status_code == 400  # AI disabled, still counted
    assert client.post("/api/v1/ai/ask", json={"question": "hi"}).status_code == 429
