"""DELETE /api/v1/auth/account: browser session only, confirmations, full cleanup, no resurrection by late work."""
import time

from backend import totp
from backend.worker import process_item

from .conftest import PW, bearer
from .test_multiuser import bob  # noqa: F401  (fixture)
from .test_totp import enable, next_code

URL = "/api/v1/auth/account"


def body(**kw):
    return {"password": PW, "username": "bob", **kw}


def rm(c, **kw):
    return c.request("DELETE", URL, json=body(**kw))


def uid_tables(state):
    return [r["name"] for r in state.repo.q("SELECT name FROM sqlite_master WHERE type='table'")
            if any(c["name"] == "user_id" for c in state.repo.q(f"PRAGMA table_info({r['name']})"))]


def populate(c, state, uid):
    n = c.post("/api/v1/capture?sync=true", json={"text": "keep #x"}).json()
    f = c.post("/api/v1/capture?sync=true", files={"file": ("m.txt", b"private memo", "text/plain")}).json()
    trash = c.post("/api/v1/capture?sync=true", json={"text": "trashed"}).json()
    arch = c.post("/api/v1/capture?sync=true", json={"text": "archived"}).json()
    c.delete(f"/api/v1/items/{trash['id']}")
    c.patch(f"/api/v1/items/{arch['id']}", json={"archived": True})
    c.post("/api/v1/reminders", json={"title": "r", "when": "tomorrow"})
    state.repo.add_push_sub(uid, f"https://push.example/{uid}", "k", "a")
    tok = c.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["read"]}).json()["token"]
    state.repo.set_mappings(uid, "telegram", [f"tg{uid}"])
    state.repo.set_prefs(uid, {"digest_enabled": True})
    for src in ("telegram", "slack", "email"):
        state.repo.kv_set_user(uid, f"last:{uid}:{src}", {"id": n["id"], "at": time.time()})
    state.repo.kv_set_user(uid, f"rpending:{uid}", {"x": 1})
    state.repo.kv_set_user(uid, f"digest:{uid}", "2026-01-01")
    return tok


def test_session_only_admin_blocked_and_confirmations(client, bob, state, app):
    tok = bob.post("/api/v1/auth/tokens", json={"name": "t", "scopes": ["admin"]}).json()["token"]
    from fastapi.testclient import TestClient
    assert TestClient(app).request("DELETE", URL, json=body(), headers=bearer(tok)).status_code == 403
    assert client.request("DELETE", URL, json={"password": PW, "username": "admin"}).status_code == 403  # admin
    assert rm(bob, password="nope").status_code == 403
    assert rm(bob, username="Bob").status_code == 400  # exact match
    assert bob.get("/api/v1/auth/me").status_code == 200


def test_totp_required(client, bob, app):
    uid = bob.get("/api/v1/auth/me").json()["id"]
    secret, codes = enable(bob, client.app.state.cap, uid)
    st = app.state.cap
    assert rm(bob).status_code == 403
    assert rm(bob, totp_code="000000").status_code == 403
    assert bob.get("/api/v1/auth/me").status_code == 200
    assert rm(bob, totp_code=next_code(secret, st, uid)).status_code == 200


def test_recovery_code_accepted(client, bob, app):
    uid = bob.get("/api/v1/auth/me").json()["id"]
    _, codes = enable(bob, app.state.cap, uid)
    assert rm(bob, totp_code=codes[0]).status_code == 200


def test_delete_removes_everything_and_spares_others(client, bob, state, app):
    uid = bob.get("/api/v1/auth/me").json()["id"]
    aid = client.get("/api/v1/auth/me").json()["id"]
    tok = populate(bob, state, uid)
    populate(client, state, aid)
    # a prepared export for bob
    assert bob.post("/api/v1/export", json={"password": PW}).status_code == 200
    ex = state.settings.data_dir / "exports"
    assert any(ex.iterdir()) and any(e["uid"] == uid for e in state.exports.values())
    files_bob = {r["stored_name"] for r in state.repo.q("SELECT a.stored_name FROM assets a JOIN items i ON i.id=a.item_id WHERE i.user_id=?", uid)}
    assert files_bob and all((state.settings.upload_dir / f).exists() for f in files_bob)
    other_files = {p.name for p in state.settings.upload_dir.iterdir()} - files_bob
    admin_items = state.repo.q1("SELECT COUNT(*) n FROM items WHERE user_id=?", aid)["n"]

    r = rm(bob)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert bob.get("/api/v1/auth/me").status_code == 401
    assert bob.get("/api/v1/items", headers=bearer(tok)).status_code == 401
    for t in uid_tables(state):
        if t != "users":
            assert state.repo.q1(f"SELECT COUNT(*) n FROM {t} WHERE user_id=?", uid)["n"] == 0, t
    assert state.repo.get_user(uid) is None
    assert state.repo.q1("SELECT COUNT(*) n FROM items_fts WHERE rowid NOT IN (SELECT id FROM items)")["n"] == 0
    assert not state.repo.q("SELECT key FROM kv WHERE key LIKE ? OR key IN (?,?,?)", f"last:{uid}:%", f"prefs:{uid}", f"rpending:{uid}", f"digest:{uid}")
    assert not any((state.settings.upload_dir / f).exists() for f in files_bob)
    assert not list(ex.iterdir()) and not any(e["uid"] == uid for e in state.exports.values())
    # admin untouched
    assert state.repo.q1("SELECT COUNT(*) n FROM items WHERE user_id=?", aid)["n"] == admin_items
    assert {p.name for p in state.settings.upload_dir.iterdir()} == other_files
    assert state.repo.q("SELECT key FROM kv WHERE key LIKE ?", f"last:{aid}:%")
    assert client.get("/api/v1/auth/me").status_code == 200


def test_late_work_cannot_resurrect(client, bob, state):
    uid = bob.get("/api/v1/auth/me").json()["id"]
    iid = bob.post("/api/v1/capture", json={"text": "late"}).json()["id"]
    f = bob.post("/api/v1/capture?sync=true", files={"file": ("m.txt", b"memo", "text/plain")}).json()
    assert rm(bob).status_code == 200
    assert process_item(state, iid) == "error"  # worker handed an id after deletion
    state.repo.set_embedding(iid, [0.1] * 4)
    state.repo.kv_set_user(uid, f"last:{uid}:telegram", {"id": iid})
    state.repo.set_prefs(uid, {"a": 1})
    state.repo.kv_set_user(uid, f"rpending:{uid}", {})
    assert state.repo.q1("SELECT COUNT(*) n FROM kv WHERE key LIKE ?", f"%:{uid}%")["n"] == 0
    assert state.repo.q1("SELECT COUNT(*) n FROM kv WHERE key=?", f"prefs:{uid}")["n"] == 0
    try:
        state.repo.add_asset(uid, iid, "a1", "x.txt", "x.txt", "text/plain", 1, "file")
        raise AssertionError("asset added for deleted user")
    except ValueError:
        pass
    assert state.repo.q1("SELECT COUNT(*) n FROM items WHERE user_id=?", uid)["n"] == 0
    assert list(state.settings.upload_dir.iterdir()) == []
    assert f["assets"]  # sanity: the upload existed before deletion
