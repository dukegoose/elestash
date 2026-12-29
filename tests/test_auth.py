from fastapi.testclient import TestClient

from backend import security
from .conftest import PW, bearer


def test_first_run_setup_flow(anon):
    assert anon.get("/api/v1/auth/setup-status").json() == {"setup_required": True}
    assert anon.post("/api/v1/auth/setup", json={"username": "a", "password": "short"}).status_code == 422
    r = anon.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
    assert r.status_code == 201
    assert anon.get("/api/v1/auth/setup-status").json() == {"setup_required": False}
    assert anon.post("/api/v1/auth/setup", json={"username": "b", "password": PW}).status_code == 409
    assert anon.get("/api/v1/auth/me").json()["username"] == "a"


def test_password_is_argon2id(client, state):
    h = state.repo.get_user_by_name("admin")["password_hash"]
    assert h.startswith("$argon2id$")


def test_cookie_flags(anon):
    r = anon.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
    c = r.headers["set-cookie"].lower()
    assert "httponly" in c and "samesite=lax" in c and "secure" not in c


def test_protected_routes_require_auth(anon):
    for method, path in [("get", "/api/v1/items"), ("post", "/api/v1/capture"), ("get", "/api/v1/tags"),
                         ("get", "/api/v1/reminders"), ("get", "/api/v1/settings"), ("post", "/api/v1/ai/ask"),
                         ("get", "/api/v1/auth/tokens"), ("get", "/api/v1/auth/me"), ("get", "/api/v1/media/" + "a" * 32)]:
        assert getattr(anon, method)(path).status_code == 401, path
    assert anon.get("/health").status_code == 200


def test_login_logout(client, app):
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/auth/me").status_code == 401
    c2 = TestClient(app)
    assert c2.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert c2.post("/api/v1/auth/login", json={"username": "nobody", "password": PW}).status_code == 401
    assert c2.post("/api/v1/auth/login", json={"username": "admin", "password": PW}).status_code == 200
    assert c2.get("/api/v1/auth/me").status_code == 200


def test_session_stored_hashed(client, state):
    raw = client.cookies.get(security.SESSION_COOKIE)
    assert state.repo.q1("SELECT 1 x FROM sessions WHERE token_hash=?", raw) is None
    assert state.repo.q1("SELECT 1 x FROM sessions WHERE token_hash=?", security.hash_token(raw))


def test_login_rate_limit(client, app):
    c = TestClient(app)
    for _ in range(5):
        assert c.post("/api/v1/auth/login", json={"username": "admin", "password": "bad"}).status_code == 401
    assert c.post("/api/v1/auth/login", json={"username": "admin", "password": PW}).status_code == 429


def test_csrf_origin_check(client):
    body = {"text": "x"}
    assert client.post("/api/v1/items", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/v1/items", json=body, headers={"Origin": "http://testserver"}).status_code == 201
    assert client.post("/api/v1/items", json=body, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/v1/items", headers={"Origin": "https://evil.example"}).status_code == 200  # safe method


def test_scoped_tokens_and_revocation(client, anon, make_token, state):
    tok, tid = make_token("capture:write")
    assert state.repo.q1("SELECT 1 x FROM api_tokens WHERE token_hash=?", tok) is None  # only hash stored
    r = anon.post("/api/v1/capture?sync=true", json={"text": "from shortcut", "source": "shortcut"}, headers=bearer(tok))
    assert r.status_code == 201 and "shortcut" in {t["name"] for t in r.json()["tags"]}
    assert anon.get("/api/v1/items", headers=bearer(tok)).status_code == 403  # no read scope
    assert anon.get("/api/v1/auth/tokens", headers=bearer(tok)).status_code == 403
    rtok, _ = make_token("read")
    assert anon.get("/api/v1/items", headers=bearer(rtok)).status_code == 200
    assert anon.post("/api/v1/capture", json={"text": "x"}, headers=bearer(rtok)).status_code == 403
    atok, _ = make_token("admin")
    assert anon.get("/api/v1/auth/tokens", headers=bearer(atok)).status_code == 200
    # list never exposes secrets; revoke
    assert all("token" not in t and "token_hash" not in t for t in client.get("/api/v1/auth/tokens").json()["tokens"])
    assert client.delete(f"/api/v1/auth/tokens/{tid}").status_code == 200
    assert anon.post("/api/v1/capture", json={"text": "x"}, headers=bearer(tok)).status_code == 401
    assert client.post("/api/v1/auth/tokens", json={"name": "x", "scopes": ["root"]}).status_code == 422


def test_bearer_ignores_csrf_but_bad_token_rejected(anon):
    assert anon.get("/api/v1/items", headers=bearer("nope")).status_code == 401


def test_secret_key_generated_and_persisted(tmp_path):
    from backend.config import Settings
    s = Settings(data_dir=tmp_path / "d", _env_file=None).prepare()
    f = tmp_path / "d" / ".secret_key"
    assert f.stat().st_mode & 0o777 == 0o600 and s.secret_key == f.read_text()
    assert Settings(data_dir=tmp_path / "d", _env_file=None).prepare().secret_key == s.secret_key


def test_legacy_cookie_still_authenticates(client):
    client.post("/api/v1/auth/setup", json={"username": "a", "password": "correct horse battery"})
    tok = client.cookies.get(security.SESSION_COOKIE)
    client.cookies.clear()
    client.cookies.set(security.LEGACY_SESSION_COOKIE, tok)
    assert client.get("/api/v1/auth/me").status_code == 200


def test_setup_rejects_bad_username(anon):
    for bad in ("   ", "a b", "x/y"):
        assert anon.post("/api/v1/auth/setup", json={"username": bad, "password": "correct horse battery"}).status_code == 422


def test_login_limiter_ignores_whitespace_and_case(client, app):
    for u in ("admin", " ADMIN ", "Admin  ", "\tadmin", "admin ", "aDmin"):
        app.state.cap.limiter.fail(f"user:{u.strip().lower()}")
    r = client.post("/api/v1/auth/login", json={"username": "  Admin", "password": "wrong-password"})
    assert r.status_code == 429
