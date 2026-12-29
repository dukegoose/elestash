import asyncio

import httpx
import pytest

from backend import __version__, updates
from backend.config import Settings
from backend.main import create_app
from tests.conftest import FakeEmbedder, FakeTranscriber, bearer, make_settings


def fetch(handler):
    return updates.fetch_latest(httpx.MockTransport(handler))


def ok(text, status=200):
    return lambda req: httpx.Response(status, content=text)


def test_parse_source_strict():
    assert updates.parse_source('__version__ = "0.3.2"\n') == "0.3.2"
    assert updates.parse_source('__version__ = "10.0.12"') == "10.0.12"
    for bad in ['__version__ = "0.3"', '__version__ = "0.3.2-rc1"', '__version__ = "01.2.3"', '__version__ = "1.2.3"; import os',
                'import os\n__version__ = "1.2.3"', '__version__ = "1.2.3"\n\n\n', '', '__version__ = "1.2.3" # x', '__version__ = "1.2.3456789012"']:
        assert updates.parse_source(bad) is None, bad


def test_numeric_compare():
    assert updates.is_newer("0.10.0", "0.9.0")
    assert updates.is_newer("1.0.0", "0.99.99")
    assert not updates.is_newer("0.3.1", "0.3.1")
    assert not updates.is_newer("0.3.0", "0.3.1")
    assert not updates.is_newer("junk", "0.3.1")


def test_fetch_ok_and_request_is_anonymous():
    seen = []

    def h(req):
        seen.append(req)
        return httpx.Response(200, content='__version__ = "0.4.0"\n')
    assert asyncio.run(fetch(h)) == "0.4.0"
    r = seen[0]
    assert str(r.url) == updates.URL and r.method == "GET"
    assert not {"cookie", "authorization"} & set(r.headers) and __version__ not in str(r.headers) + str(r.url)


@pytest.mark.parametrize("handler", [
    ok("x", 404), ok("x", 500),
    lambda req: httpx.Response(302, headers={"location": "https://evil.example/"}),
    lambda req: httpx.Response(200, content=b'__version__ = "9.9.9"\n' + b"#" * 5000),
    ok("garbage"),
    lambda req: (_ for _ in ()).throw(httpx.ConnectError("offline")),
    lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
])
def test_fetch_failures_are_none(handler):
    assert asyncio.run(fetch(handler)) is None


def test_cap_stops_reading():
    read = []

    class S(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(1000):
                read.append(1)
                yield b"a" * 1024

    assert asyncio.run(fetch(lambda req: httpx.Response(200, stream=S()))) is None
    assert len(read) <= 6


def test_loop_schedule_and_survives_errors(monkeypatch, state):
    calls = []

    async def fake(transport=None):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return "99.0.0"
    monkeypatch.setattr(updates, "fetch_latest", fake)

    async def run():
        t = asyncio.create_task(updates.update_loop(state, first_delay=0.05, interval=0.05))
        await asyncio.sleep(0.01)
        assert not calls  # waits before the first check
        await asyncio.sleep(0.3)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
    asyncio.run(run())
    assert len(calls) >= 2 and state.latest_version == "99.0.0"


def test_default_enabled_and_env_opt_out(monkeypatch, tmp_path):
    assert Settings(_env_file=None).update_check is True
    monkeypatch.setenv("ELESTASH_UPDATE_CHECK", "false")
    assert Settings(_env_file=None).update_check is False


@pytest.mark.parametrize("enabled,background,started", [(True, False, False), (False, False, False), (False, True, False), (True, True, True)])
def test_lifespan_scheduling(monkeypatch, tmp_path, enabled, background, started):
    from fastapi.testclient import TestClient
    from backend import main
    ran = []

    async def fake_loop(state):
        ran.append(1)
        await asyncio.sleep(3600)
    monkeypatch.setattr(main, "update_loop", fake_loop)

    async def idle(state):  # keep the real scheduler's DB thread out of the test
        await asyncio.sleep(3600)
    monkeypatch.setattr(main, "scheduler_loop", idle)
    cfg = make_settings(tmp_path, update_check=enabled)
    cfg.disable_background = not background
    with TestClient(create_app(cfg, embedder=FakeEmbedder(), transcriber=FakeTranscriber())):
        pass
    assert bool(ran) is started


def test_endpoint_auth_and_no_network(client, state, make_token, anon, monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("endpoint must not fetch")
    monkeypatch.setattr(updates, "fetch_latest", boom)
    assert anon.get("/api/v1/update").status_code == 401
    r = client.get("/api/v1/update")
    assert r.status_code == 200 and r.json() == {"available": False, "latest": None, "current": __version__}
    state.latest_version = "99.1.0"
    assert client.get("/api/v1/update").json() == {"available": True, "latest": "99.1.0", "current": __version__}
    state.latest_version = __version__
    assert client.get("/api/v1/update").json()["available"] is False
    tok, _ = make_token("admin")
    assert client.get("/api/v1/update", headers=bearer(tok)).status_code == 403


def test_endpoint_admin_only(client, app):
    from fastapi.testclient import TestClient
    assert client.post("/api/v1/users", json={"username": "bob", "password": "correct horse battery 2"}).status_code == 201
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": "bob", "password": "correct horse battery 2"}).status_code == 200
    assert c.get("/api/v1/update").status_code == 403
