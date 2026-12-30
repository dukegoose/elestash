"""Sign out everywhere: session-only, ends all of the user's web sessions, integrations only when asked."""
from fastapi.testclient import TestClient

from .conftest import PW, bearer
from .test_multiuser import add_user

URL = "/api/v1/auth/logout-all"


def second_session(app, name="admin"):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": name, "password": PW}).status_code == 200
    return c


def setup_integrations(c, state, uid, tag="a"):
    tok = c.post("/api/v1/auth/tokens", json={"name": tag, "scopes": ["read"]}).json()["token"]
    c.post("/api/v1/settings/extension-pairing-code", json={"name": "ext"})
    c.post("/api/v1/settings/pairing-code")
    state.repo.add_push_sub(uid, f"https://push.example/{tag}", "k", "a")
    return tok


def counts(state, uid):
    q = lambda t: state.repo.q1(f"SELECT COUNT(*) n FROM {t} WHERE user_id=?", uid)["n"]
    return dict(sessions=q("sessions"), push=q("push_subscriptions"), ext=q("extension_pairing_codes"), chat=q("pairing_codes"),
                tokens=state.repo.q1("SELECT COUNT(*) n FROM api_tokens WHERE user_id=? AND revoked_at IS NULL", uid)["n"])


def test_api_token_rejected(client):
    tok = client.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["admin"]}).json()["token"]
    assert TestClient(client.app).post(URL, headers=bearer(tok)).status_code == 403


def test_ends_all_sessions_and_clears_cookie(client, app):
    other = second_session(app)
    r = client.post(URL)
    assert r.json() == {"ok": True, "disconnected_integrations": False}
    assert "elestash" in r.headers["set-cookie"].lower() or "max-age=0" in r.headers["set-cookie"].lower()
    assert client.get("/api/v1/auth/me").status_code == 401
    assert other.get("/api/v1/auth/me").status_code == 401


def test_default_keeps_integrations(client, app, state):
    uid = client.get("/api/v1/auth/me").json()["id"]
    tok = setup_integrations(client, state, uid)
    client.post(URL, json={})
    c = counts(state, uid)
    assert (c["sessions"], c["push"], c["ext"], c["chat"], c["tokens"]) == (0, 1, 1, 1, 1)
    assert TestClient(app).get("/api/v1/auth/me", headers=bearer(tok)).status_code == 200


def test_disconnect_integrations_and_other_user_untouched(client, app, state):
    uid = client.get("/api/v1/auth/me").json()["id"]
    bob, bid = add_user(client, app)
    btok = setup_integrations(bob, state, bid, "b")
    tok = setup_integrations(client, state, uid)
    r = client.post(URL, json={"disconnect_integrations": True})
    assert r.json()["disconnected_integrations"] is True
    c = counts(state, uid)
    assert (c["sessions"], c["push"], c["ext"], c["chat"], c["tokens"]) == (0, 0, 0, 1, 0)
    assert TestClient(app).get("/api/v1/auth/me", headers=bearer(tok)).status_code == 401
    b = counts(state, bid)
    assert (b["sessions"], b["push"], b["ext"], b["tokens"]) == (1, 1, 1, 1)
    assert bob.get("/api/v1/auth/me").status_code == 200
    assert TestClient(app).get("/api/v1/auth/me", headers=bearer(btok)).status_code == 200
