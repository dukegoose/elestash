"""Multi-user: isolation between libraries, administrator-only account management, mappings, routing, migration."""
import asyncio
import json
import os
import sqlite3
import stat

import pytest
from fastapi.testclient import TestClient

from backend import ai_client, reminders
from backend.config import Settings
from backend.connectors import imap_intake
from backend.connectors.telegram_bot import TelegramConnector
from backend.db import Repo
from backend.main import create_app
from backend.service import save_connector_config
from .conftest import PW, FakeEmbedder, FakeTranscriber, bearer, make_settings, setup_admin, tagnames
from .test_connectors import FakeTG, mail, upd

PW2 = "another long passphrase"


def add_user(admin, app, name="bob"):
    r = admin.post("/api/v1/users", json={"username": name, "password": PW})
    assert r.status_code == 201, r.text
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": name, "password": PW}).status_code == 200
    return c, r.json()["id"]


@pytest.fixture
def bob(client, app):
    return add_user(client, app)[0]


@pytest.fixture
def bob_id(client, bob):
    return bob.get("/api/v1/auth/me").json()["id"]


@pytest.fixture
def world(client, bob):
    """Admin ('A') owns a rich library; returns the ids bob will probe."""
    note = client.post("/api/v1/capture?sync=true", json={"text": "zeppelin airship secret #blimps"}).json()
    chk = client.post("/api/v1/capture?sync=true", json={"text": "- milk\n- eggs"}).json()
    up = client.post("/api/v1/capture?sync=true", files={"file": ("memo.txt", b"private memo words", "text/plain")}).json()
    rem = client.post("/api/v1/reminders", json={"title": "A reminder", "when": "tomorrow"}).json()
    tok = client.post("/api/v1/auth/tokens", json={"name": "a-tok", "scopes": ["read"]}).json()
    tag = next(t for t in client.get("/api/v1/tags").json()["tags"] if t["name"] == "blimps")
    return dict(note=note["id"], chk=chk["id"], cid=chk["checklist"][0]["id"], up=up["id"], asset=up["assets"][0]["id"],
                rem=rem["id"], tid=tok["id"], tag=tag["id"])


# ---------- route enumeration: a new endpoint must be classified here or this test fails ----------
PUBLIC = {"GET /health", "GET /api/v1/extension/info", "POST /api/v1/extension/pair", "GET /api/v1/auth/setup-status", "POST /api/v1/auth/setup", "POST /api/v1/auth/login", "POST /api/v1/auth/logout", "POST /api/v1/auth/login/totp"}
ADMIN_ONLY = {"GET /api/v1/update", "GET /api/v1/users", "POST /api/v1/users", "POST /api/v1/users/{uid}/disable", "POST /api/v1/users/{uid}/enable",
              "POST /api/v1/users/{uid}/password", "POST /api/v1/users/{uid}/reset-totp", "DELETE /api/v1/users/{uid}", "PUT /api/v1/users/{uid}/mappings",
              "PUT /api/v1/settings/connectors/{name}", "POST /api/v1/settings/test-ai"}
# endpoints that take someone else's object id: user B must get 404 for user A's id
BY_ID = {
    "GET /api/v1/items/{iid}": lambda c, w: c.get(f"/api/v1/items/{w['note']}"),
    "PATCH /api/v1/items/{iid}": lambda c, w: c.patch(f"/api/v1/items/{w['note']}", json={"title": "pwned"}),
    "DELETE /api/v1/items/{iid}": lambda c, w: c.delete(f"/api/v1/items/{w['note']}"),
    "POST /api/v1/items/{iid}/restore": lambda c, w: c.post(f"/api/v1/items/{w['note']}/restore"),
    "DELETE /api/v1/items/{iid}/permanent": lambda c, w: c.delete(f"/api/v1/items/{w['note']}/permanent"),
    "GET /api/v1/items/{iid}/suggestions": lambda c, w: c.get(f"/api/v1/items/{w['note']}/suggestions"),
    "POST /api/v1/items/{iid}/suggestions/ignore": lambda c, w: c.post(f"/api/v1/items/{w['note']}/suggestions/ignore", json={"kind": "tag", "name": "a"}),
    "POST /api/v1/items/{iid}/checklist": lambda c, w: c.post(f"/api/v1/items/{w['chk']}/checklist", json={"text": "x"}),
    "PATCH /api/v1/items/{iid}/checklist/{cid}": lambda c, w: c.patch(f"/api/v1/items/{w['chk']}/checklist/{w['cid']}", json={"text": "x"}),
    "POST /api/v1/items/{iid}/checklist/{cid}/toggle": lambda c, w: c.post(f"/api/v1/items/{w['chk']}/checklist/{w['cid']}/toggle"),
    "DELETE /api/v1/items/{iid}/checklist/{cid}": lambda c, w: c.delete(f"/api/v1/items/{w['chk']}/checklist/{w['cid']}"),
    "POST /api/v1/items/{iid}/convert": lambda c, w: c.post(f"/api/v1/items/{w['chk']}/convert", json={"to": "note"}),
    "GET /api/v1/media/{asset_id}": lambda c, w: c.get(f"/api/v1/media/{w['asset']}"),
    "GET /api/v1/media/{asset_id}/preview": lambda c, w: c.get(f"/api/v1/media/{w['asset']}/preview"),
    "PATCH /api/v1/tags/{tid}": lambda c, w: c.patch(f"/api/v1/tags/{w['tag']}", json={"name": "mine", "color": "#112233"}),
    "DELETE /api/v1/tags/{tid}": lambda c, w: c.delete(f"/api/v1/tags/{w['tag']}"),
    "PATCH /api/v1/reminders/{rid}": lambda c, w: c.patch(f"/api/v1/reminders/{w['rem']}", json={"title": "x"}),
    "POST /api/v1/reminders/{rid}/complete": lambda c, w: c.post(f"/api/v1/reminders/{w['rem']}/complete"),
    "POST /api/v1/reminders/{rid}/dismiss": lambda c, w: c.post(f"/api/v1/reminders/{w['rem']}/dismiss"),
    "DELETE /api/v1/reminders/{rid}": lambda c, w: c.delete(f"/api/v1/reminders/{w['rem']}"),
    "DELETE /api/v1/auth/tokens/{tid}": lambda c, w: c.delete(f"/api/v1/auth/tokens/{w['tid']}"),
}
# list/create endpoints with no foreign id: covered by the content tests below
OWN_ONLY = {"GET /api/v1/usage", "GET /api/v1/push/vapid", "GET /api/v1/push/subscriptions", "POST /api/v1/push/subscriptions", "DELETE /api/v1/push/subscriptions/{sid}", "GET /api/v1/items", "POST /api/v1/items", "POST /api/v1/capture", "GET /api/v1/tags", "POST /api/v1/tags",
            "GET /api/v1/reminders", "POST /api/v1/reminders", "POST /api/v1/ai/ask", "GET /api/v1/settings", "PUT /api/v1/settings",
            "GET /api/v1/auth/me", "POST /api/v1/auth/password", "POST /api/v1/auth/logout-all", "DELETE /api/v1/auth/account", "POST /api/v1/auth/totp/setup", "POST /api/v1/auth/totp/confirm", "POST /api/v1/auth/totp/disable", "POST /api/v1/auth/totp/recovery-codes", "GET /api/v1/auth/tokens", "POST /api/v1/auth/tokens",
            # chat linking: session-only, covered by tests/test_pairing.py
            "GET /api/v1/settings/linked-accounts", "POST /api/v1/settings/pairing-code",
            "POST /api/v1/settings/extension-pairing-code", "GET /api/v1/extension/connection", "DELETE /api/v1/extension/connection", "GET /api/v1/extension/tags", "POST /api/v1/extension/capture",
            "DELETE /api/v1/settings/linked-accounts/{kind}/{external_id}",
            # batch B: cross-user cases are in tests/test_batch_b.py
            "POST /api/v1/items/bulk", "POST /api/v1/items/bulk/undo", "POST /api/v1/items/link", "POST /api/v1/items/reorder", "GET /api/v1/items/{iid}/related",
            "DELETE /api/v1/items/{iid}/related/{other}", "GET /api/v1/pages", "POST /api/v1/pages", "PATCH /api/v1/pages/{pid}",
            # export: session-only, own library only; cross-user cases in tests/test_export.py
            "POST /api/v1/export", "GET /api/v1/export/{download_id}",
            "DELETE /api/v1/pages/{pid}", "PUT /api/v1/pages/{pid}/items/{iid}", "DELETE /api/v1/pages/{pid}/items/{iid}"}


def all_routes(app):
    app.openapi_schema = None  # every route is in the schema (the SPA catch-all is the only exclusion)
    return {f"{m.upper()} {path}" for path, ops in app.openapi()["paths"].items() for m in ops
            if path.startswith("/api/v1") or path == "/health"}


def test_every_route_is_classified(app):
    classified = PUBLIC | ADMIN_ONLY | set(BY_ID) | OWN_ONLY
    assert all_routes(app) == classified, f"unclassified: {all_routes(app) - classified}; stale: {classified - all_routes(app)}"


def test_every_non_public_route_needs_login(app, anon):
    for r in all_routes(app) - PUBLIC:
        m, path = r.split(" ", 1)
        url = path.replace("{asset_id}", "a" * 32).replace("{name}", "ai")
        for k in ("iid", "cid", "tid", "rid", "uid"):
            url = url.replace("{" + k + "}", "1")
        assert anon.request(m, url, json={}).status_code == 401, r


def test_non_admin_forbidden_on_admin_routes(app, bob, client):
    for r in ADMIN_ONLY:
        m, path = r.split(" ", 1)
        url = path.replace("{uid}", "1").replace("{name}", "ai")
        assert bob.request(m, url, json={}).status_code == 403, r


def test_cross_user_access_is_404(app, bob, client, world):
    for route, call in BY_ID.items():
        r = call(bob, world)
        assert r.status_code == 404, f"{route} -> {r.status_code}"
    # nothing of A's changed
    assert client.get(f"/api/v1/items/{world['note']}").json()["title"].startswith("zeppelin")
    assert client.get(f"/api/v1/items/{world['chk']}").json()["checklist"][0]["done"] is False
    assert client.get(f"/api/v1/items/{world['chk']}").json()["kind"] == "checklist"
    assert client.get(f"/api/v1/media/{world['asset']}").status_code == 200
    assert [t["id"] for t in client.get("/api/v1/auth/tokens").json()["tokens"] if not t["revoked_at"]] == [world["tid"]]
    assert next(t for t in client.get("/api/v1/tags").json()["tags"] if t["id"] == world["tag"])["name"] == "blimps"
    assert [r["id"] for r in client.get("/api/v1/reminders").json()["reminders"]] == [world["rem"]]


def test_bob_cannot_reach_a_item_via_reminder_or_trash(bob, client, world):
    assert bob.post("/api/v1/reminders", json={"item_id": world["note"], "when": "tomorrow"}).status_code == 404
    assert bob.get("/api/v1/items?trash=true").json()["items"] == []
    client.delete(f"/api/v1/items/{world['note']}")
    assert bob.get("/api/v1/items?trash=true").json()["items"] == []
    assert bob.post(f"/api/v1/items/{world['note']}/restore").status_code == 404


def test_lists_and_search_are_scoped(bob, client, world):
    assert bob.get("/api/v1/items").json()["items"] == []
    assert bob.get("/api/v1/tags").json()["tags"] == []
    assert bob.get("/api/v1/reminders").json()["reminders"] == []
    assert bob.get("/api/v1/items?q=zeppelin").json()["items"] == []  # keyword
    assert bob.get("/api/v1/items?q=airship+secret").json()["items"] == []
    assert bob.get("/api/v1/items?q=private+memo+words").json()["items"] == []  # extracted file text
    assert bob.get("/api/v1/items?tag=blimps").json()["items"] == []
    assert bob.get("/api/v1/items?date=today").json()["items"] == []
    st = client.app.state.cap
    assert st.repo.embedding_rows(1, {}) and st.repo.embedding_rows(2, {}) == []  # semantic candidates are per owner


def test_search_filters_before_limit(bob, client):
    for _ in range(6):
        client.post("/api/v1/capture?sync=true", json={"text": "alpha beta gamma delta"})
    mine = bob.post("/api/v1/capture?sync=true", json={"text": "alpha beta gamma delta"}).json()
    r = bob.get("/api/v1/items?q=alpha+beta+gamma&limit=1").json()["items"]
    assert [i["id"] for i in r] == [mine["id"]]


def test_semantic_only_match_not_leaked(bob, client, monkeypatch):
    client.post("/api/v1/capture?sync=true", json={"text": "quarterly budget forecast"})
    # force the lexical side to find nothing so only embeddings could match
    monkeypatch.setattr("backend.search.fts_match", lambda q: "")
    assert client.get("/api/v1/items?q=quarterly+budget+forecast").json()["items"]
    assert bob.get("/api/v1/items?q=quarterly+budget+forecast").json()["items"] == []


def test_asset_url_is_private(bob, anon, client, world):
    url = f"/api/v1/media/{world['asset']}"
    assert client.get(url).status_code == 200
    assert bob.get(url).status_code == 404 and anon.get(url).status_code == 401
    tok = bob.post("/api/v1/auth/tokens", json={"name": "b", "scopes": ["admin"]}).json()["token"]
    assert anon.get(url, headers=bearer(tok)).status_code == 404


def test_tags_are_per_user(bob, client, world, state):
    bob.post("/api/v1/capture", json={"text": "my note #blimps"})
    bt = next(t for t in bob.get("/api/v1/tags").json()["tags"] if t["name"] == "blimps")
    assert bt["id"] != world["tag"]
    assert bob.post("/api/v1/tags", json={"name": "blimps"}).status_code == 409  # unique within a user...
    assert client.post("/api/v1/tags", json={"name": "bobonly"}).status_code == 201  # ...not across users
    assert bob.patch(f"/api/v1/tags/{bt['id']}", json={"color": "#010203"}).status_code == 200
    assert next(t for t in client.get("/api/v1/tags").json()["tags"] if t["name"] == "blimps")["color"] != "#010203"
    assert bob.delete(f"/api/v1/tags/{bt['id']}").status_code == 200
    assert client.get(f"/api/v1/items/{world['note']}").json()["tags"] and "blimps" in tagnames(client.get(f"/api/v1/items/{world['note']}").json())


def test_database_refuses_cross_user_links(bob, client, world, state, bob_id):
    r = state.repo
    mine = bob.post("/api/v1/capture", json={"text": "bob note"}).json()["id"]
    with pytest.raises(ValueError):
        r.create_item(bob_id, title="x", parent_id=world["note"])
    with pytest.raises(sqlite3.DatabaseError):  # bypassing the Repo checks still fails at the DB
        r.x("INSERT INTO items(user_id,parent_id,created_at,updated_at) VALUES(?,?,'x','x')", bob_id, world["note"])
    with pytest.raises(sqlite3.DatabaseError):
        r.x("INSERT INTO item_tags VALUES(?,?,0)", mine, world["tag"])
    with pytest.raises(sqlite3.DatabaseError):
        r.x("INSERT INTO reminders(user_id,item_id,due_at,created_at) VALUES(?,?,'x','x')", bob_id, world["note"])
    with pytest.raises(ValueError):
        r.add_asset(bob_id, world["note"], "a" * 32, "s", "o", "text/plain", 1, "file")
    assert r.add_check(bob_id, world["chk"], "x") is None


def test_ai_ask_and_audit_are_scoped(bob, client, state, monkeypatch, bob_id):
    seen = []
    monkeypatch.setattr(ai_client, "chat", lambda cfg, msgs: seen.append(msgs[0]["content"]) or "answer [1]")
    client.put("/api/v1/settings/connectors/ai", json={"enabled": True, "base_url": "http://llm/v1", "model": "m"})
    client.post("/api/v1/capture?sync=true", json={"text": "zeppelin airship secret"})
    bob.post("/api/v1/capture?sync=true", json={"text": "zeppelin fan club notes"})
    r = bob.post("/api/v1/ai/ask", json={"question": "zeppelin"}).json()
    assert "airship secret" not in seen[-1] and "fan club" in seen[-1]
    assert all(i == r["context_item_ids"][0] for i in r["context_item_ids"])
    rows = state.repo.q("SELECT user_id, item_ids FROM ai_audit_logs")
    assert [x["user_id"] for x in rows] == [bob_id]
    assert not set(json.loads(rows[0]["item_ids"])) & {i["id"] for i in client.get("/api/v1/items").json()["items"]}


def test_health_is_minimal(anon, client, bob, world):
    h = anon.get("/health").json()
    assert h["status"] == "ok" and "counts" not in h and "items" not in json.dumps(h)


def test_api_responses_not_cacheable(client, world):
    assert client.get("/api/v1/items").headers["cache-control"] == "private, no-store"
    assert "no-store" in client.get(f"/api/v1/media/{world['asset']}").headers["cache-control"]


# ---------- accounts ----------
def test_first_account_is_admin_and_no_public_signup(client, anon, bob):
    assert client.get("/api/v1/auth/me").json()["is_admin"] is True
    assert bob.get("/api/v1/auth/me").json()["is_admin"] is False
    assert setup_admin(anon, "x").status_code == 409
    assert anon.post("/api/v1/users", json={"username": "x", "password": PW}).status_code == 401
    assert bob.post("/api/v1/users", json={"username": "x", "password": PW}).status_code == 403


def test_admin_creates_users_with_validation(client):
    assert client.post("/api/v1/users", json={"username": "ok", "password": "short"}).status_code == 422
    assert client.post("/api/v1/users", json={"username": "bad name!", "password": PW}).status_code == 422
    assert client.post("/api/v1/users", json={"username": "ok", "password": PW}).status_code == 201
    assert client.post("/api/v1/users", json={"username": "OK", "password": PW}).status_code == 409  # case-insensitive
    users = client.get("/api/v1/users").json()["users"]
    assert [u["username"] for u in users] == ["admin", "ok"] and "password_hash" not in json.dumps(users)


def test_admin_token_scope_is_not_server_admin(bob, client, anon):
    t = bob.post("/api/v1/auth/tokens", json={"name": "full", "scopes": ["admin"]}).json()["token"]
    assert anon.get("/api/v1/items", headers=bearer(t)).status_code == 200  # full access to bob's OWN library
    assert anon.post("/api/v1/items", json={"text": "n"}, headers=bearer(t)).status_code == 201
    assert anon.get("/api/v1/users", headers=bearer(t)).status_code == 403
    assert "connectors" not in anon.get("/api/v1/settings", headers=bearer(t)).json()
    at = client.post("/api/v1/auth/tokens", json={"name": "adm", "scopes": ["admin"]}).json()["token"]
    assert anon.get("/api/v1/users", headers=bearer(at)).status_code == 403  # even the admin's tokens: session required
    assert anon.post("/api/v1/auth/password", json={"current_password": PW, "new_password": PW2}, headers=bearer(at)).status_code == 403


def test_token_writes_to_owner_library(client, bob, anon):
    t = bob.post("/api/v1/auth/tokens", json={"name": "cap", "scopes": ["capture:write"]}).json()["token"]
    assert anon.post("/api/v1/capture", json={"text": "from shortcut"}, headers=bearer(t)).status_code == 201
    assert [i["body"] for i in bob.get("/api/v1/items").json()["items"]] == ["from shortcut"]
    assert client.get("/api/v1/items").json()["items"] == []


def test_change_password(bob, app, anon):
    bob2 = TestClient(app)
    bob2.post("/api/v1/auth/login", json={"username": "bob", "password": PW})
    body = {"current_password": "nope", "new_password": PW2}
    assert bob.post("/api/v1/auth/password", json=body).status_code == 403
    assert bob.post("/api/v1/auth/password", json={"current_password": PW, "new_password": "short"}).status_code == 422
    assert bob.post("/api/v1/auth/password", json={"current_password": PW, "new_password": PW2}).status_code == 200
    assert bob2.get("/api/v1/auth/me").status_code == 401  # other sessions ended
    assert bob.get("/api/v1/auth/me").status_code == 200  # this one continues on a fresh session
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW2}).status_code == 200


def test_change_password_is_rate_limited(bob):
    for _ in range(5):
        assert bob.post("/api/v1/auth/password", json={"current_password": "x", "new_password": PW2}).status_code == 403
    assert bob.post("/api/v1/auth/password", json={"current_password": PW, "new_password": PW2}).status_code == 429


def test_disable_ends_access_and_enable_restores_login(client, bob, bob_id, app, anon):
    t = bob.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["read"]}).json()["token"]
    assert client.post(f"/api/v1/users/{bob_id}/disable").status_code == 200
    assert bob.get("/api/v1/auth/me").status_code == 401
    assert anon.get("/api/v1/items", headers=bearer(t)).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 401
    assert client.post(f"/api/v1/users/{bob_id}/enable").status_code == 200
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    assert anon.get("/api/v1/items", headers=bearer(t)).status_code == 401  # token stays revoked
    assert bob.get("/api/v1/auth/me").status_code == 401  # old session stays ended


def test_reset_password_ends_sessions_and_tokens(client, bob, bob_id, anon):
    t = bob.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["read"]}).json()["token"]
    assert client.post(f"/api/v1/users/{bob_id}/password", json={"password": "short"}).status_code == 422
    assert client.post(f"/api/v1/users/{bob_id}/password", json={"password": PW2}).status_code == 200
    assert bob.get("/api/v1/auth/me").status_code == 401
    assert anon.get("/api/v1/items", headers=bearer(t)).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"username": "bob", "password": PW2}).status_code == 200


def test_admin_account_is_protected(client):
    assert client.post("/api/v1/users/1/disable").status_code == 409
    assert client.delete("/api/v1/users/1").status_code == 409
    assert client.post("/api/v1/users/1/password", json={"password": PW2}).status_code == 409
    assert client.post("/api/v1/users/999/disable").status_code == 404
    assert client.get("/api/v1/auth/me").status_code == 200


def test_remove_user_deletes_everything_and_ids_are_not_reused(client, bob, bob_id, app, state):
    bob.post("/api/v1/capture?sync=true", files={"file": ("m.txt", b"bobs words", "text/plain")}, data={"text": "hi #mine"})
    bob.post("/api/v1/reminders", json={"title": "r", "when": "tomorrow"})
    bob.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["read"]})
    client.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["777"], "email": ["bob@example.com"]})
    client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"admin keeps", "text/plain")})
    assert len(list(state.settings.upload_dir.iterdir())) == 2
    assert client.delete(f"/api/v1/users/{bob_id}").status_code == 200
    r = state.repo
    for tbl in ("items", "tags", "reminders", "api_tokens", "sessions", "connector_maps", "ai_audit_logs"):
        assert r.q1(f"SELECT 1 x FROM {tbl} WHERE user_id=?", bob_id) is None, tbl
    assert r.q1("SELECT 1 x FROM kv WHERE key LIKE ?", f"prefs:{bob_id}") is None
    assert r.q("SELECT rowid FROM items_fts WHERE items_fts MATCH 'bobs'") == []
    assert len(list(state.settings.upload_dir.iterdir())) == 1  # only the admin's file remains
    new, new_id = add_user(client, app, "carol")
    assert new_id > bob_id  # AUTOINCREMENT: a removed id is never handed out again
    assert new.get("/api/v1/items").json()["items"] == [] and new.get("/api/v1/auth/me").json()["mappings"] == {"telegram": [], "email": []}
    assert state.repo.mapped_user("telegram", "777") is None
    assert len(client.get("/api/v1/items").json()["items"]) == 1


def test_admin_cannot_read_other_libraries(client, bob):
    n = bob.post("/api/v1/capture?sync=true", files={"file": ("m.txt", b"bobs words", "text/plain")}, data={"text": "bob private"}).json()
    assert client.get("/api/v1/items").json()["items"] == []
    assert client.get("/api/v1/items?q=private").json()["items"] == []
    assert client.get(f"/api/v1/items/{n['id']}").status_code == 404
    assert client.get(n["assets"][0]["url"]).status_code == 404
    assert client.delete(f"/api/v1/items/{n['id']}/permanent").status_code == 404
    assert "bob private" not in json.dumps(client.get("/api/v1/users").json())


# ---------- preferences & server settings ----------
def test_preferences_are_per_user_and_connectors_admin_only(client, bob):
    assert bob.put("/api/v1/settings", json={"timezone": "Asia/Tokyo", "theme": "dark"}).status_code == 200
    assert client.get("/api/v1/settings").json()["timezone"] == "UTC"
    s = bob.get("/api/v1/settings").json()
    assert s["timezone"] == "Asia/Tokyo" and s["theme"] == "dark" and "connectors" not in s
    assert "connectors" in client.get("/api/v1/settings").json()
    assert bob.put("/api/v1/settings/connectors/ai", json={"enabled": True}).status_code == 403
    assert bob.post("/api/v1/settings/test-ai").status_code == 403
    assert client.put("/api/v1/settings/connectors/ai", json={"model": "m"}).status_code == 200


def test_reminders_use_the_owners_timezone(client, bob):
    client.put("/api/v1/settings", json={"timezone": "UTC"})
    bob.put("/api/v1/settings", json={"timezone": "Asia/Tokyo"})
    a = client.post("/api/v1/reminders", json={"title": "x", "when": "2999-01-01 09:00"}).json()["due_at"]
    b = bob.post("/api/v1/reminders", json={"title": "x", "when": "2999-01-01 09:00"}).json()["due_at"]
    assert a.startswith("2999-01-01T09:00") and b.startswith("2999-01-01T00:00")  # Tokyo 09:00 = 00:00 UTC


# ---------- connector mappings & routing ----------
def test_mapping_management(client, bob, bob_id):
    assert bob.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["1"]}).status_code == 403
    assert client.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["abc"]}).status_code == 422
    assert client.put(f"/api/v1/users/{bob_id}/mappings", json={"email": ["nope"]}).status_code == 422
    r = client.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["42"], "email": ["Bob@Example.com"]})
    assert r.json()["mappings"] == {"telegram": ["42"], "email": ["bob@example.com"]}
    assert client.put("/api/v1/users/1/mappings", json={"telegram": ["42"]}).status_code == 409  # one identity, one user
    assert client.put("/api/v1/users/1/mappings", json={"telegram": ["41"], "email": ["bob@example.com"]}).status_code == 409
    assert client.get("/api/v1/users").json()["users"][0]["mappings"]["telegram"] == []  # failed update applied nothing
    assert bob.get("/api/v1/auth/me").json()["mappings"]["telegram"] == ["42"]


@pytest.fixture
def two_tg(state, client, bob, bob_id):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "1:a", "confirm": True})
    client.put("/api/v1/users/1/mappings", json={"telegram": ["10"]})
    client.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["20"]})
    bot = TelegramConnector(state, client=FakeTG())
    return bot


def test_telegram_routes_to_mapped_user_and_ignores_others(two_tg, client, bob, bob_id, state):
    asyncio.run(two_tg.handle_update(upd("for bob", uid=20)))
    asyncio.run(two_tg.handle_update(upd("for admin", uid=10)))
    assert asyncio.run(two_tg.handle_update(upd("stranger", uid=30))) is None
    assert [i["body"] for i in bob.get("/api/v1/items").json()["items"]] == ["for bob"]
    assert [i["body"] for i in client.get("/api/v1/items").json()["items"]] == ["for admin"]
    client.post(f"/api/v1/users/{bob_id}/disable")
    assert asyncio.run(two_tg.handle_update(upd("blocked", uid=20))) is None
    client.post(f"/api/v1/users/{bob_id}/enable")
    assert [i["body"] for i in state.repo.list_items(bob_id, {})] == ["for bob"]


def test_telegram_stop_start_is_per_telegram_user(two_tg, state, bob_id):
    assert "Paused" in asyncio.run(two_tg.handle_update(upd("/stop", uid=20)))
    assert "Paused" in asyncio.run(two_tg.handle_update(upd("x", uid=20)))
    assert asyncio.run(two_tg.handle_update(upd("still saves", uid=10))).startswith("Saved")  # admin unaffected
    assert state.repo.list_items(bob_id, {}) == []
    assert "on" in asyncio.run(two_tg.handle_update(upd("/start", uid=20)))
    assert asyncio.run(two_tg.handle_update(upd("now saves", uid=20))).startswith("Saved")
    assert asyncio.run(two_tg.handle_update(upd("/stop", uid=30))) is None  # unmapped users cannot even use commands


def test_email_routes_to_mapped_sender(state, client, bob, bob_id):
    client.put("/api/v1/users/1/mappings", json={"email": ["me@example.com"]})
    client.put(f"/api/v1/users/{bob_id}/mappings", json={"email": ["bob@example.com"]})
    assert imap_intake.ingest(state, mail(frm="bob@example.com", subject="bob's mail"))
    assert imap_intake.ingest(state, mail(frm="me@example.com", subject="admin mail"))
    assert imap_intake.ingest(state, mail(frm="eve@example.com")) is None
    assert [i["title"] for i in state.repo.list_items(bob_id, {})] == ["bob's mail"]
    assert [i["title"] for i in state.repo.list_items(1, {})] == ["admin mail"]
    client.post(f"/api/v1/users/{bob_id}/disable")
    assert imap_intake.ingest(state, mail(frm="bob@example.com")) is None


def test_reminder_routing(state, client, bob, bob_id, monkeypatch):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "1:a"})
    save_connector_config(state, "imap", {"enabled": True, "host": "h", "smtp_host": "smtp", "username": "u", "password": "p",
                                          "notify_to": "admin@example.com"})
    client.put("/api/v1/users/1/mappings", json={"telegram": ["10"]})
    client.put(f"/api/v1/users/{bob_id}/mappings", json={"telegram": ["20", "21"]})
    state.repo.create_reminder(1, "admin task", "2020-01-01T00:00:00+00:00")
    state.repo.create_reminder(bob_id, "bob task", "2020-01-01T00:00:00+00:00")
    mails, sent = [], []

    class SMTP:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def starttls(self): ...
        def login(self, *a): ...
        def send_message(self, m): mails.append((m["To"], m["Subject"]))
    monkeypatch.setattr(reminders.smtplib, "SMTP", SMTP)
    assert reminders.deliver_due(state, lambda chat, t: sent.append((chat, t))) == 2
    assert sorted(sent) == [(10, "⏰ Reminder: admin task"), (20, "⏰ Reminder: bob task"), (21, "⏰ Reminder: bob task")]
    assert mails == [("admin@example.com", "⏰ Reminder: admin task")]  # bob has no email destination: nothing sent, never to admin's address
    client.put(f"/api/v1/users/{bob_id}/mappings", json={"email": ["bob@example.com"]})
    state.repo.create_reminder(bob_id, "bob again", "2020-01-01T00:00:00+00:00")
    mails.clear()
    reminders.deliver_due(state, lambda *a: None)
    assert mails == [("bob@example.com", "⏰ Reminder: bob again")]


def test_disabled_users_reminders_wait(state, client, bob_id, bob):
    state.repo.create_reminder(bob_id, "later", "2020-01-01T00:00:00+00:00")
    client.post(f"/api/v1/users/{bob_id}/disable")
    assert reminders.deliver_due(state, lambda *a: None) == 0
    assert state.repo.q1("SELECT status FROM reminders")["status"] == "pending"


# ---------- migration ----------
LEGACY_SCHEMA = """
CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at TEXT NOT NULL);
CREATE TABLE api_tokens(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, scopes TEXT NOT NULL, created_at TEXT NOT NULL, last_used_at TEXT, revoked_at TEXT);
CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE items(id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'note', url TEXT, source TEXT NOT NULL DEFAULT 'web',
  pinned INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
  local_only INTEGER NOT NULL DEFAULT 0, processing_status TEXT NOT NULL DEFAULT 'ready',
  meta TEXT NOT NULL DEFAULT '{}', embedding BLOB, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT);
CREATE TABLE checklist_items(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tags(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, color TEXT NOT NULL DEFAULT '#888888');
CREATE TABLE item_tags(item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, auto INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(item_id, tag_id));
CREATE TABLE assets(id TEXT PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  stored_name TEXT NOT NULL, original_name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, kind TEXT NOT NULL);
CREATE TABLE reminders(id INTEGER PRIMARY KEY, item_id INTEGER REFERENCES items(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT '', due_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', delivered_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE ai_audit_logs(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, provider TEXT NOT NULL, action TEXT NOT NULL, item_ids TEXT NOT NULL, ok INTEGER NOT NULL);
CREATE VIRTUAL TABLE items_fts USING fts5(title, body, content, tags, tokenize='porter unicode61');
"""


def legacy_db(path):
    """A v1 single-user DB in WAL mode whose recent writes are still only in the -wal file (returns the open writer)."""
    from backend import security
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA wal_autocheckpoint=0")
    c.executescript(LEGACY_SCHEMA)
    c.execute("PRAGMA user_version=1")
    c.execute("INSERT INTO users VALUES(1,'old',?, '2020')", (security.hash_password(PW),))
    c.execute("INSERT INTO sessions VALUES(?,1,'2999-01-01T00:00:00')", (security.hash_token("sess-old"),))
    c.execute("INSERT INTO api_tokens(user_id,name,token_hash,scopes,created_at) VALUES(1,'t',?,'read','2020')", (security.hash_token("tok-old"),))
    c.execute("INSERT INTO items(id,title,body,created_at,updated_at) VALUES(1,'legacy note','zeppelin legacy','2020','2020')")
    c.execute("INSERT INTO items(id,parent_id,title,created_at,updated_at) VALUES(2,1,'child','2020','2020')")
    c.execute("INSERT INTO items_fts(rowid,title,body,content,tags) VALUES(1,'legacy note','zeppelin legacy','','legacytag')")
    c.execute("INSERT INTO tags VALUES(5,'legacytag','#123456')")
    c.execute("INSERT INTO item_tags VALUES(1,5,0)")
    c.execute("INSERT INTO reminders(item_id,title,due_at,created_at) VALUES(1,'old reminder','2999','2020')")
    c.execute("INSERT INTO ai_audit_logs(ts,provider,action,item_ids,ok) VALUES('2020','p','ask','[1]',1)")
    c.execute("INSERT INTO kv VALUES('user:prefs',?)", (json.dumps({"timezone": "Europe/Paris", "theme": "dark"}),))
    c.execute("INSERT INTO kv VALUES('connector:telegram',?)", (json.dumps({"enabled": True, "allowed_user_ids": [42, 43], "bot_token": "enc"}),))
    c.execute("INSERT INTO kv VALUES('connector:imap',?)", (json.dumps({"enabled": True, "allowed_senders": ["Me@Example.com"], "host": "h"}),))
    c.execute("INSERT INTO kv VALUES('telegram:paused','[43]')")
    return c


def bak_files(d):
    return sorted(d.glob("*.bak"))


def check_migrated(app, tmp_path):
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": "old", "password": PW}).status_code == 200
    me = c.get("/api/v1/auth/me").json()
    assert me["id"] == 1 and me["is_admin"] is True and me["mappings"] == {"telegram": ["42", "43"], "email": ["me@example.com"]}
    items = c.get("/api/v1/items").json()["items"]
    assert {i["title"] for i in items} == {"legacy note", "child"}
    assert [i["id"] for i in c.get("/api/v1/items?q=zeppelin").json()["items"]] == [1]  # FTS survived
    assert [i["id"] for i in c.get("/api/v1/items?tag=legacytag").json()["items"]] == [1]
    assert c.get("/api/v1/tags").json()["tags"][0]["color"] == "#123456"
    assert [r["title"] for r in c.get("/api/v1/reminders").json()["reminders"]] == ["old reminder"]
    s = c.get("/api/v1/settings").json()
    assert s["timezone"] == "Europe/Paris" and s["theme"] == "dark"
    assert "allowed_user_ids" not in s["connectors"]["telegram"] and "allowed_senders" not in s["connectors"]["imap"]
    assert app.state.cap.repo.mapped_user("telegram", 43)["paused"] == 1 and app.state.cap.repo.mapped_user("telegram", 42)["paused"] == 0
    assert TestClient(app).get("/api/v1/items", headers=bearer("tok-old")).status_code == 200  # old API token still works
    c2 = TestClient(app)
    c2.cookies.set("elestash_session", "sess-old")
    assert c2.get("/api/v1/auth/me").status_code == 200  # old session still works
    return c


def test_migration_from_single_user_db(tmp_path):
    cfg = make_settings(tmp_path)
    cfg.data_dir.mkdir()
    db = cfg.data_dir / "elestash.db"
    writer = legacy_db(db)
    assert db.with_name("elestash.db-wal").stat().st_size > 0  # recent rows live only in the WAL
    app = create_app(cfg, embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    writer.close()
    baks = bak_files(cfg.data_dir)
    assert len(baks) == 1 and stat.S_IMODE(baks[0].stat().st_mode) == 0o600
    b = sqlite3.connect(baks[0])
    assert b.execute("SELECT title FROM items WHERE id=1").fetchone()[0] == "legacy note"  # WAL contents included
    assert b.execute("PRAGMA user_version").fetchone()[0] == 1  # pristine pre-migration copy
    assert "is_admin" not in [r[1] for r in b.execute("PRAGMA table_info(users)")]
    b.close()
    c = check_migrated(app, tmp_path)
    # tags are now per user
    r = app.state.cap.repo
    assert r.q1("PRAGMA user_version")["user_version"] == 15
    new, _ = add_user(c, app, "bob")
    assert new.post("/api/v1/tags", json={"name": "legacytag"}).status_code == 201
    assert new.get("/api/v1/items").json()["items"] == []
    assert r.q("PRAGMA foreign_key_check") == []
    assert r.q1("PRAGMA foreign_keys")["foreign_keys"] == 1
    # idempotent: opening again neither re-migrates nor makes another backup
    app.state.cap.repo.close()
    app2 = create_app(cfg, embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert len(bak_files(cfg.data_dir)) == 1
    assert len(TestClient(app2).post("/api/v1/auth/login", json={"username": "old", "password": PW}).json()) == 2


def test_migration_rolls_back_on_failure(tmp_path, monkeypatch):
    p = tmp_path / "legacy.db"
    legacy_db(p).close()
    orig = Repo._upgrade_v1

    def boom(self):
        orig(self)
        raise RuntimeError("disk full")
    monkeypatch.setattr(Repo, "_upgrade_v1", boom)
    with pytest.raises(RuntimeError):
        Repo(p)
    c = sqlite3.connect(p)
    assert c.execute("PRAGMA user_version").fetchone()[0] == 1
    assert "is_admin" not in [r[1] for r in c.execute("PRAGMA table_info(users)")]
    assert c.execute("SELECT COUNT(*) FROM tags").fetchone()[0] == 1 and c.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
    c.close()
    monkeypatch.undo()
    r = Repo(p)  # retry succeeds
    assert r.q1("PRAGMA user_version")["user_version"] == 15 and r.get_user(1)["is_admin"] == 1


def test_migration_of_legacy_capture_db_filename(tmp_path):
    cfg = Settings(data_dir=tmp_path / "data", max_upload_mb=1, disable_background=True, _env_file=None)
    cfg.data_dir.mkdir()
    legacy_db(cfg.data_dir / "capture.db").close()
    assert cfg.db_path.name == "capture.db"
    app = create_app(cfg, embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert not (cfg.data_dir / "elestash.db").exists()
    assert [b.name.startswith("capture.db.pre-multiuser-") for b in bak_files(cfg.data_dir)] == [True]
    check_migrated(app, tmp_path)


def test_fresh_database_setup(tmp_path):
    cfg = make_settings(tmp_path)
    app = create_app(cfg, embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert bak_files(cfg.data_dir) == []  # nothing to back up
    r = app.state.cap.repo
    assert r.q1("PRAGMA user_version")["user_version"] == 15 and r.user_count() == 0
    c = TestClient(app)
    assert c.get("/api/v1/auth/setup-status").json() == {"setup_required": True}
    assert setup_admin(c, "first").status_code == 201
    assert c.get("/api/v1/auth/me").json()["is_admin"] is True
    assert c.post("/api/v1/capture", json={"text": "works on a fresh db"}).status_code == 201


def test_backup_survives_missing_data_dir_perms(tmp_path):
    p = tmp_path / "x.db"
    legacy_db(p).close()
    Repo(p).close()
    (b,) = bak_files(tmp_path)
    assert stat.S_IMODE(os.stat(b).st_mode) == 0o600
