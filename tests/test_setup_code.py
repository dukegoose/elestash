import threading
import time

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from .conftest import PW, SETUP_CODE, FakeEmbedder, FakeTranscriber, make_settings, setup_admin


def mk(tmp_path, **kw):
    return create_app(make_settings(tmp_path, **kw), FakeEmbedder(), FakeTranscriber())


def test_missing_wrong_and_correct_code(anon, state):
    r = anon.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
    assert r.status_code == 403
    assert setup_admin(anon, "a", code="wrong-code-wrong").status_code == 403
    assert setup_admin(anon, "a", code="tëst-setup-code-1234").status_code == 403  # non-ASCII must not crash
    assert state.repo.user_count() == 0
    assert setup_admin(anon, "a").status_code == 201


def test_code_cannot_be_reused(anon, state):
    assert setup_admin(anon, "a").status_code == 201
    assert state.setup_code is None
    assert setup_admin(anon, "b").status_code == 409
    assert state.repo.user_count() == 1


def test_failed_create_keeps_code(anon, state):
    assert setup_admin(anon, "bad name").status_code == 422
    assert state.setup_code == SETUP_CODE


def test_concurrent_setup_creates_one_admin(anon, state):
    codes = []
    def go(i):
        codes.append(setup_admin(TestClient(anon.app), f"u{i}").status_code)
    ts = [threading.Thread(target=go, args=(i,)) for i in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [201] + [409] * 5 and state.repo.user_count() == 1


def test_rate_limit_and_recovery(anon, state):
    for _ in range(5):
        assert setup_admin(anon, code="nope-nope-nope").status_code == 403
    assert setup_admin(anon, code="nope-nope-nope").status_code == 429
    assert setup_admin(anon).status_code == 429  # even the right code waits: limit is checked first
    for q in state.limiter._f.values():  # age the failures past the window
        q.clear(); q.append(time.monotonic() - 301)
    assert setup_admin(anon).status_code == 201


def test_untrusted_forwarded_header_does_not_bypass_limit(anon):
    for i in range(5):
        r = anon.post("/api/v1/auth/setup", headers={"x-forwarded-for": f"9.9.9.{i}"},
                      json={"username": "a", "password": PW, "setup_code": "nope-nope-nope"})
        assert r.status_code == 403
    r = anon.post("/api/v1/auth/setup", headers={"x-forwarded-for": "9.9.9.99"},
                  json={"username": "a", "password": PW, "setup_code": "nope-nope-nope"})
    assert r.status_code == 429


def test_generated_code_logged_and_accepted_loosely(tmp_path, capsys):
    app = mk(tmp_path, setup_code="")
    with TestClient(app) as c:
        out = capsys.readouterr().out
        code = app.state.cap.setup_code
        grouped = "-".join(code[i:i + 4] for i in range(0, 16, 4))
        assert len(code) == 16 and grouped in out
        assert setup_admin(c, code=grouped.lower().replace("-", " ")).status_code == 201


def test_generated_code_rotates_on_restart(tmp_path):
    a, b = mk(tmp_path, setup_code=""), mk(tmp_path, setup_code="")
    assert a.state.cap.setup_code != b.state.cap.setup_code
    assert setup_admin(TestClient(b), code=a.state.cap.setup_code).status_code == 403


def test_env_code_used_and_not_logged(tmp_path, capsys):
    with TestClient(mk(tmp_path)):
        out = capsys.readouterr().out
    assert "ELESTASH_SETUP_CODE" in out and SETUP_CODE not in out


@pytest.mark.parametrize("bad", ["short", "x" * 257])
def test_bad_configured_code_stops_startup(tmp_path, bad):
    with pytest.raises(ValueError, match="ELESTASH_SETUP_CODE"):
        mk(tmp_path, setup_code=bad)


def test_existing_install_gets_no_code(tmp_path, capsys):
    c = TestClient(mk(tmp_path))
    assert setup_admin(c).status_code == 201
    app = mk(tmp_path, setup_code="")
    with TestClient(app) as c2:
        assert app.state.cap.setup_code is None
        assert "setup code" not in capsys.readouterr().out.lower()
        assert c2.get("/api/v1/auth/setup-status").json() == {"setup_required": False}
        assert c2.post("/api/v1/auth/login", json={"username": "admin", "password": PW}).status_code == 200
    # a bad configured code does not matter once an administrator exists
    mk(tmp_path, setup_code="short")
