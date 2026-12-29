import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.config import Settings
from backend.deps import client_ip
from tests.conftest import FakeEmbedder, FakeTranscriber, make_settings


class Req:
    def __init__(self, peer, **headers):
        self.client = type("C", (), {"host": peer})() if peer else None
        self.headers = type("H", (), {"getlist": lambda s, k: headers.get(k.replace("-", "_"), [])})()


def cfg(**kw):
    return Settings(_env_file=None, **kw)


def xff(peer, *lines, **kw):
    return client_ip(Req(peer, x_forwarded_for=list(lines)), cfg(**kw))


def test_empty_trust_ignores_headers():
    assert xff("10.0.0.5", "1.2.3.4") == "10.0.0.5"
    assert client_ip(Req("10.0.0.5", cf_connecting_ip=["1.2.3.4"]), cfg(client_ip_header="cf-connecting-ip")) == "10.0.0.5"


def test_untrusted_peer_cannot_spoof():
    assert xff("8.8.8.8", "1.2.3.4", trusted_proxies="10.0.0.0/8") == "8.8.8.8"


def test_xff_walks_from_right_and_repeated_lines():
    kw = dict(trusted_proxies="10.0.0.0/8, 172.18.0.2")
    assert xff("10.0.0.5", "6.6.6.6, 1.2.3.4, 10.1.1.1", **kw) == "1.2.3.4"  # left spoof ignored
    assert xff("10.0.0.5", "6.6.6.6", "1.2.3.4, 172.18.0.2", **kw) == "1.2.3.4"  # separate header lines
    assert xff("10.0.0.5", "10.2.2.2", **kw) == "10.2.2.2"  # all trusted: last safe hop
    assert xff("10.0.0.5", **kw) == "10.0.0.5"  # missing header


def test_malformed_falls_back_and_normalizes():
    kw = dict(trusted_proxies="10.0.0.0/8")
    assert xff("10.0.0.5", "1.2.3.4, garbage", **kw) == "10.0.0.5"
    assert xff("10.0.0.5", "1.2.3.4, 10.0.0.9, nope", **kw) == "10.0.0.5"
    assert xff("10.0.0.5", "::ffff:1.2.3.4", **kw) == "1.2.3.4"
    assert xff("10.0.0.5", "2001:DB8:0:0::1", **kw) == "2001:db8::1"


def test_cf_header_only_when_configured():
    c = cfg(trusted_proxies="10.0.0.5", client_ip_header="cf-connecting-ip")
    assert client_ip(Req("10.0.0.5", cf_connecting_ip=["1.2.3.4"], x_forwarded_for=["9.9.9.9"]), c) == "1.2.3.4"
    assert client_ip(Req("10.0.0.5", cf_connecting_ip=["bad"]), c) == "10.0.0.5"
    assert client_ip(Req("10.0.0.5", cf_connecting_ip=["1.1.1.1", "2.2.2.2"]), c) == "10.0.0.5"
    assert client_ip(Req("10.0.0.5", x_forwarded_for=["9.9.9.9"]), c) == "10.0.0.5"  # xff ignored in cf mode


@pytest.mark.parametrize("kw", [dict(trusted_proxies="10.0.0.0/33"), dict(trusted_proxies="nope"),
                                dict(client_ip_header="x-real-ip")])
def test_invalid_settings_rejected(kw):
    with pytest.raises(ValueError):
        cfg(**kw)


def test_login_limiter_uses_forwarded_ip_only_when_trusted(tmp_path):
    def attempts(**kw):
        c = TestClient(main.create_app(make_settings(tmp_path, **kw), FakeEmbedder(), FakeTranscriber()))
        c.post("/api/v1/auth/setup", json={"username": "admin", "password": "correct horse battery"})
        codes = []
        for i in range(12):  # attacker rotates a spoofed XFF and the username to dodge both keys
            codes.append(c.post("/api/v1/auth/login", json={"username": f"u{i}", "password": "wrongwrong"},
                                headers={"X-Forwarded-For": f"1.2.3.{i}"}).status_code)
        return codes
    assert 429 in attempts()  # testclient peer is untrusted: spoofing buys nothing


def test_uvicorn_proxy_headers_disabled(monkeypatch):
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: seen.update(k))
    monkeypatch.setattr(main, "create_app", lambda s: None)
    main.run()
    assert seen["proxy_headers"] is False


@pytest.mark.parametrize("dist", [False, True])
def test_docs_disabled_by_default(tmp_path, monkeypatch, dist):
    if dist:
        d = tmp_path / "dist"
        d.mkdir()
        (d / "index.html").write_text("<html>x</html>")
        monkeypatch.setattr(main, "DIST", d)
    else:
        monkeypatch.setattr(main, "DIST", tmp_path / "none")
    c = TestClient(main.create_app(make_settings(tmp_path), FakeEmbedder(), FakeTranscriber()))
    for p in ("/api/docs", "/api/openapi.json", "/redoc", "/docs", "/docs/oauth2-redirect", "/openapi.json"):
        r = c.get(p)
        assert r.status_code == 404 or (dist and not p.startswith("/api") and "openapi" not in r.text), p
        assert "swagger" not in r.text.lower() and '"paths"' not in r.text


def test_docs_opt_in(tmp_path):
    c = TestClient(main.create_app(make_settings(tmp_path, enable_api_docs=True), FakeEmbedder(), FakeTranscriber()))
    assert c.get("/api/openapi.json").status_code == 200
    assert c.get("/api/docs").status_code == 200
    assert "redoc" not in c.get("/redoc").text.lower()  # 404, or the SPA shell if a frontend build exists
