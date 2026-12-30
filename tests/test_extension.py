"""Batch A: extension pairing, tags:read, token expiry/revocation, paired-token path restriction, v10 -> v11 migration."""
import threading
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from backend import security
from backend.db import Repo
from backend.service import EXT_PAIR_RE

from .conftest import PW, bearer
from .test_multiuser import add_user

X = "/api/v1/extension"
SC = ["capture:write", "tags:read", "read", "admin"]


def code(c, scopes=None, name="Laptop"):
    r = c.post("/api/v1/settings/extension-pairing-code", json={"name": name, **({"scopes": scopes} if scopes else {})})
    assert r.status_code == 200, r.text
    return r.json()["code"]


def pair(anon, c, scopes=None):
    r = anon.post(f"{X}/pair", json={"code": code(c, scopes)})
    assert r.status_code == 201, r.text
    return r.json()


def past(state, table="extension_pairing_codes"):
    state.repo.x(f"UPDATE {table} SET expires_at='2000-01-01T00:00:00+00:00'")


def test_info_and_health(anon):
    assert anon.get(f"{X}/info").json()["product"] == "elestash"
    h = anon.get("/health").json()
    assert h["extension_api_version"] == 1 and h["status"] == "ok" and "models" in h


def test_pair_defaults_and_shape(anon, client, state):
    c = code(client)
    assert len(c.replace("-", "")) == 12 and EXT_PAIR_RE.fullmatch(c.replace("-", ""))
    assert state.repo.q1("SELECT code_hash FROM extension_pairing_codes")["code_hash"] == security.hash_token(c.replace("-", ""))
    r = anon.post(f"{X}/pair", json={"code": c.lower()})  # dashes/case are cosmetic
    assert r.status_code == 201
    j = r.json()
    assert j["scopes"] == ["capture:write", "tags:read"] and j["username"] == "admin" and j["token"].startswith("cap_")
    assert j["server_instance_id"] and j["server_instance_id"] == state.repo.kv_get("server:instance_id")
    exp = datetime.fromisoformat(j["expires_at"])
    assert timedelta(days=364) < exp - datetime.now(UTC) <= timedelta(days=365)
    assert state.repo.q1("SELECT token_hash FROM api_tokens")["token_hash"] == security.hash_token(j["token"])  # only the hash is stored


def test_code_needs_session_and_valid_scopes(anon, client, make_token):
    assert anon.post("/api/v1/settings/extension-pairing-code", json={"name": "x"}).status_code == 401
    tok, _ = make_token("admin")
    assert client.post("/api/v1/settings/extension-pairing-code", json={"name": "x"}, headers=bearer(tok)).status_code == 403
    for bad in (["admin"], [], ["nope"]):
        assert client.post("/api/v1/settings/extension-pairing-code", json={"name": "x", "scopes": bad}).status_code == 422
    assert client.post("/api/v1/settings/extension-pairing-code", json={"name": ""}).status_code == 422


def test_scopes_chosen_at_code_creation(anon, client):
    j = pair(anon, client, ["capture:write"])
    assert j["scopes"] == ["capture:write"]
    assert anon.get(f"{X}/tags", headers=bearer(j["token"])).status_code == 403


def test_replay_and_expiry(anon, client, state):
    c = code(client)
    assert anon.post(f"{X}/pair", json={"code": c}).status_code == 201
    assert anon.post(f"{X}/pair", json={"code": c}).status_code == 400
    c = code(client)
    past(state)
    assert anon.post(f"{X}/pair", json={"code": c}).status_code == 400
    assert state.repo.q1("SELECT COUNT(*) n FROM api_tokens")["n"] == 1


def test_new_code_replaces_old(anon, client):
    old, new = code(client), code(client)
    assert anon.post(f"{X}/pair", json={"code": old}).status_code == 400
    assert anon.post(f"{X}/pair", json={"code": new}).status_code == 201


def test_concurrent_redemption(app, client, state):
    c = code(client)
    out = []

    def go():
        out.append(TestClient(app).post(f"{X}/pair", json={"code": c}).status_code)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(out) == [201] + [400] * 5
    assert state.repo.q1("SELECT COUNT(*) n FROM api_tokens")["n"] == 1


def test_chat_code_cannot_pair_and_vice_versa(anon, client, state):
    chat = client.post("/api/v1/settings/pairing-code").json()["code"]
    assert anon.post(f"{X}/pair", json={"code": chat}).status_code == 400
    ext = code(client)
    assert state.repo.consume_pairing_code(security.hash_token(ext.replace("-", "")), "telegram", "1") == "invalid"
    assert state.repo.q1("SELECT COUNT(*) n FROM api_tokens")["n"] == 0


def test_generation_rate_limit(client):
    for _ in range(5):
        code(client)
    assert client.post("/api/v1/settings/extension-pairing-code", json={"name": "x"}).status_code == 429


def test_failed_exchange_limits(anon, client, state):
    for _ in range(5):
        assert anon.post(f"{X}/pair", json={"code": "AAAA-AAAA-AAAA"}).status_code == 400
    assert anon.post(f"{X}/pair", json={"code": code(client)}).status_code == 429  # per-IP, even for a valid code
    state.ext_pair_ip.reset("testclient")
    for _ in range(30):
        state.ext_pair_global.fail("all")
    assert anon.post(f"{X}/pair", json={"code": code(client)}).status_code == 429  # global
    assert state.ext_pair_ip is not state.ext_pair_global


def test_disabled_user_cannot_pair_and_tokens_die(anon, client, app, state):
    b, bid = add_user(client, app)
    tok = pair(anon, b)["token"]
    assert anon.get(f"{X}/connection", headers=bearer(tok)).status_code == 200
    c2 = code(b)
    assert client.post(f"/api/v1/users/{bid}/disable").status_code == 200
    assert anon.get(f"{X}/connection", headers=bearer(tok)).status_code == 401
    assert anon.post(f"{X}/pair", json={"code": c2}).status_code == 400


def test_connection_any_token_and_cookie_ignored(anon, client, make_token):
    j = pair(anon, client)
    r = anon.get(f"{X}/connection", headers=bearer(j["token"])).json()
    assert r["username"] == "admin" and r["scopes"] == ["capture:write", "tags:read"] and r["expires_at"] == j["expires_at"]
    assert r["max_upload_mb"] == 1 and r["link_previews"] is True and r["server_instance_id"] == j["server_instance_id"]
    for s in ("capture:write", "read", "tags:read", "admin"):
        tok, _ = make_token(s)
        ok = anon.get(f"{X}/connection", headers=bearer(tok))
        assert ok.status_code == 200 and ok.json()["expires_at"] is None
    # the signed-in cookie session must not work on extension endpoints
    for m, p in (("GET", "connection"), ("GET", "tags"), ("DELETE", "connection")):
        assert client.request(m, f"{X}/{p}").status_code == 401, p
    assert client.get(f"{X}/connection", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_tags_scopes(anon, client, make_token):
    client.post("/api/v1/tags", json={"name": "alpha", "color": "#112233"})
    for s, code_ in (("tags:read", 200), ("read", 200), ("admin", 200), ("capture:write", 403)):
        tok, _ = make_token(s)
        r = anon.get(f"{X}/tags", headers=bearer(tok))
        assert r.status_code == code_, s
    t = anon.get(f"{X}/tags", headers=bearer(make_token("tags:read")[0])).json()["tags"]
    assert [x["name"] for x in t] == ["alpha"]
    assert set(t[0]) == {"name", "color", "parent_id", "hidden"}  # names only: no counts or keywords
    # tags:read does not open the existing tag endpoint; manual tokens may carry it
    tok, _ = make_token("tags:read")
    assert anon.get("/api/v1/tags", headers=bearer(tok)).status_code == 403
    assert client.post("/api/v1/auth/tokens", json={"name": "n", "scopes": ["tags:read"]}).status_code == 201


def test_tags_user_isolation(anon, client, app):
    client.post("/api/v1/tags", json={"name": "secret", "color": "#112233"})
    b, _ = add_user(client, app)
    tok = pair(anon, b)["token"]
    assert anon.get(f"{X}/tags", headers=bearer(tok)).json()["tags"] == []


def test_disconnect_revokes_only_that_token(anon, client):
    a, b = pair(anon, client)["token"], pair(anon, client)["token"]
    assert anon.delete(f"{X}/connection", headers=bearer(a)).status_code == 200
    assert anon.get(f"{X}/connection", headers=bearer(a)).status_code == 401  # next request
    assert anon.get(f"{X}/connection", headers=bearer(b)).status_code == 200


def test_disconnect_manual_token(anon, client, make_token):
    tok, tid = make_token("capture:write")
    other, _ = make_token("read")
    assert anon.delete(f"{X}/connection", headers=bearer(tok)).status_code == 200
    assert anon.get(f"{X}/connection", headers=bearer(tok)).status_code == 401
    assert anon.get(f"{X}/connection", headers=bearer(other)).status_code == 200


def test_revoke_from_settings_list(anon, client):
    j = pair(anon, client)
    row = next(t for t in client.get("/api/v1/auth/tokens").json()["tokens"] if t["name"] == "Laptop")
    assert row["expires_at"] == j["expires_at"]
    assert client.delete(f"/api/v1/auth/tokens/{row['id']}").status_code == 200
    assert anon.get(f"{X}/connection", headers=bearer(j["token"])).status_code == 401


def test_token_expiry(anon, client, state):
    j = pair(anon, client)
    assert anon.get(f"{X}/connection", headers=bearer(j["token"])).status_code == 200
    past(state, "extension_connections")
    assert anon.get(f"{X}/connection", headers=bearer(j["token"])).status_code == 401


def test_paired_token_blocked_outside_extension_api(anon, client):
    tok = pair(anon, client, ["capture:write", "tags:read", "read"])["token"]
    for m, p in (("GET", "/api/v1/tags"), ("GET", "/api/v1/items"), ("POST", "/api/v1/capture"), ("GET", "/api/v1/auth/me"),
                 ("GET", "/api/v1/auth/tokens")):
        assert anon.request(m, p, headers=bearer(tok), json={"text": "x"} if m == "POST" else None).status_code == 403, p
    assert anon.get("/health").status_code == 200


def test_manual_tokens_unchanged(anon, client, make_token):
    tok, _ = make_token("capture:write")
    assert anon.post("/api/v1/capture?sync=true", json={"text": "hello"}, headers=bearer(tok)).status_code == 201
    assert anon.get("/api/v1/items", headers=bearer(tok)).status_code == 403
    rd, _ = make_token("read")
    assert anon.get("/api/v1/items", headers=bearer(rd)).status_code == 200
    assert anon.get("/api/v1/tags", headers=bearer(rd)).status_code == 200
    assert client.post("/api/v1/auth/tokens", json={"name": "n", "scopes": ["bogus"]}).status_code == 422


def test_purge_removes_expired_codes(client, state):
    code(client)
    past(state)
    assert state.repo.purge_expired_auth() >= 1
    assert state.repo.q1("SELECT COUNT(*) n FROM extension_pairing_codes")["n"] == 0


def test_user_delete_cascades(anon, client, app, state):
    b, bid = add_user(client, app)
    pair(anon, b)
    code(b)
    assert client.delete(f"/api/v1/users/{bid}").status_code == 200
    for t in ("extension_pairing_codes", "extension_connections"):
        assert state.repo.q1(f"SELECT COUNT(*) n FROM {t}")["n"] == 0


# ---- migration ----
TABLES = ("extension_pairing_codes", "extension_connections", "extension_captures")


def test_fresh_db(tmp_path):
    r = Repo(tmp_path / "f.db")
    assert r.q1("PRAGMA user_version")["user_version"] == 15
    names = {x["name"] for x in r.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(TABLES) <= names
    iid = r.kv_get("server:instance_id")
    assert len(iid) == 32
    r.close()
    assert Repo(tmp_path / "f.db").kv_get("server:instance_id") == iid and not list(tmp_path.glob("*.bak"))


def test_v10_upgrade(tmp_path):
    p = tmp_path / "v10.db"
    r = Repo(p)
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep")
    tid = r.create_api_token(uid, "old", "hh", ["read"])
    r.kv_set("other", {"a": 1})
    for t in TABLES:
        r.conn.execute(f"DROP TABLE {t}")
    r.conn.execute("DELETE FROM kv WHERE key='server:instance_id'")
    r.conn.execute("PRAGMA user_version=10")
    r.conn.commit()
    r.close()
    r = Repo(p)
    assert r.q1("PRAGMA user_version")["user_version"] == 15
    assert r.get_item(uid, iid)["title"] == "keep" and r.kv_get("other") == {"a": 1}
    tok = r.api_token_by_hash("hh")
    assert tok["id"] == tid and tok["expires_at"] is None and not tok["paired"]  # old tokens: no expiry
    assert r.kv_get("server:instance_id")
    assert list(tmp_path.glob("v10.db.pre-v11-*.bak"))
    for t in TABLES:
        assert r.q1(f"SELECT COUNT(*) n FROM {t}")["n"] == 0
    r.close()
    n = len(list(tmp_path.glob("*.bak")))
    Repo(p).close()
    assert len(list(tmp_path.glob("*.bak"))) == n
