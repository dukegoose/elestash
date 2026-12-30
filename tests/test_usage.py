"""GET /api/v1/usage: stash count and approximate storage, per user, computed fresh."""
import os

from fastapi.testclient import TestClient

from .conftest import PW, bearer
from .test_extension import code

U = "/api/v1/usage"
ZERO = dict(stashes=0, archived=0, trash=0, total_bytes=0, files_bytes=0, preview_bytes=0, text_bytes=0, embedding_bytes=0, trash_bytes=0)


def bob_client(admin, app):
    assert admin.post("/api/v1/users", json={"username": "bob", "password": PW}).status_code == 201
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"username": "bob", "password": PW}).status_code == 200
    return c


def blank(state, iid, **cols):
    """Zero every text column of an item (the captured text and its stored copies), then set `cols`."""
    base = dict(title="", body="", content="", url=None, meta="{}", embedding=None)
    base.update(cols)
    state.repo.x("UPDATE items SET " + ",".join(f"{k}=?" for k in base) + " WHERE id=?", *base.values(), iid)


def test_empty_user_and_headers(client):
    r = client.get(U)
    assert r.status_code == 200 and r.json() == ZERO and "no-store" in r.headers["cache-control"]


def test_exact_bytes_unicode_checklist_ocr_embedding_other(client, state):
    it = client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"x" * 100, "text/plain")}).json()
    blank(state, it["id"], title="é😀", body="ab", content="c", url="u", meta="{}", embedding=b"\0" * 8)
    aid = it["assets"][0]["id"]
    state.repo.x("INSERT OR REPLACE INTO asset_processing(asset_id, ocr_text) VALUES(?,?)", aid, "héé")  # 5 bytes
    state.repo.x("INSERT INTO checklist_items(item_id, text) VALUES(?,?)", it["id"], "é")  # 2
    state.repo.x("INSERT INTO tags(user_id, name) VALUES(1,'tg')")  # 2
    state.repo.x("INSERT INTO pages(user_id, name) VALUES(1,'pg')")  # 2
    state.repo.x("INSERT INTO reminders(user_id, title, due_at, created_at) VALUES(1,'rr','2030-01-01','2030-01-01')")  # 2
    state.repo.x("DELETE FROM items_fts")
    j = client.get(U).json()
    text = 6 + 2 + 1 + 1 + 2 + 5 + 2 + 2 + 2 + 2 + 7  # title body content url meta ocr checklist tag page reminder, auto tags "web"+"file"
    assert j["stashes"] == 1 and j["files_bytes"] == len(b"x" * 100) and j["text_bytes"] == text and j["embedding_bytes"] == 8
    assert j["total_bytes"] == 100 + text + 8 and j["trash_bytes"] == 0


def test_fallback_matches_octet_length(client, state):
    client.post("/api/v1/capture?sync=true", json={"text": "é😀 zz #tg"})
    rows = state.repo.usage_rows(1)
    state.repo._blen = "length(CAST({} AS BLOB))"
    assert state.repo.usage_rows(1) == rows
    assert client.get(U).json()["text_bytes"] > 0


def test_counts_children_archived_attachments_not_multiplied(client, state, cap):
    a = cap("one #t1 #t2")
    b = client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"12345", "text/plain")}).json()
    state.repo.x("INSERT INTO assets(id,item_id,stored_name,original_name,mime,size,kind) VALUES('x2',?,'n','n','text/plain',7,'text')", b["id"])
    state.repo.x("UPDATE items SET parent_id=? WHERE id=?", a["id"], b["id"])
    client.post("/api/v1/items/bulk", json={"ids": [a["id"]], "action": "archive"})
    j = client.get(U).json()
    assert (j["stashes"], j["archived"], j["trash"], j["files_bytes"]) == (2, 1, 0, 12)


def test_trash_restore_undo_permanent_and_expiry(client, state, cap):
    it = client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"x" * 50, "text/plain")}).json()
    cap("other")
    before = client.get(U).json()
    assert client.delete(f"/api/v1/items/{it['id']}").status_code in (200, 204)
    j = client.get(U).json()
    assert (j["stashes"], j["trash"], j["total_bytes"]) == (1, 1, before["total_bytes"])
    assert j["trash_bytes"] >= 50
    client.post(f"/api/v1/items/{it['id']}/restore")
    assert client.get(U).json() == before
    r = client.post("/api/v1/items/bulk", json={"ids": [it["id"]], "action": "trash"})
    assert client.get(U).json()["trash"] == 1
    client.post("/api/v1/items/bulk/undo", json={"undo": r.json()["undo"]})
    assert client.get(U).json() == before
    state.repo.x("UPDATE items SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", it["id"])
    state.expire_items()
    assert client.get(U).json()["trash"] == 1
    state.repo.x("UPDATE items SET deleted_at='2000-01-01T00:00:00+00:00' WHERE id=?", it["id"])
    state.purge_trash()
    j = client.get(U).json()
    assert (j["stashes"], j["trash"], j["files_bytes"], j["trash_bytes"]) == (1, 0, 0, 0)
    it2 = cap("gone")
    client.delete(f"/api/v1/items/{it2['id']}")
    assert client.delete(f"/api/v1/items/{it2['id']}/permanent").status_code in (200, 204)
    assert client.get(U).json()["trash"] == 0


def test_previews_missing_and_foreign_files(client, app, state):
    it = client.post("/api/v1/capture?sync=true", files={"file": ("a.pdf", b"%PDF", "application/pdf")}).json()
    aid = it["assets"][0]["id"]
    pdir = state.settings.preview_dir
    (pdir / "mine.jpg").write_bytes(b"j" * 30)
    (pdir / "orphan.jpg").write_bytes(b"o" * 99)
    (state.settings.model_dir / "m.bin").write_bytes(b"m" * 99)
    state.repo.x("INSERT OR REPLACE INTO asset_processing(asset_id, preview_status, preview_filename) VALUES(?,?,?)", aid, "done", "mine.jpg")
    assert client.get(U).json()["preview_bytes"] == 30
    client.delete(f"/api/v1/items/{it['id']}")
    j = client.get(U).json()
    assert j["preview_bytes"] == 30 and j["trash_bytes"] >= 30
    for bad in ("missing.jpg", "../orphan.jpg", "/etc/hostname"):
        state.repo.x("UPDATE asset_processing SET preview_filename=? WHERE asset_id=?", bad, aid)
        assert client.get(U).json()["preview_bytes"] == 0
    os.symlink(pdir / "orphan.jpg", pdir / "link.jpg")
    state.repo.x("UPDATE asset_processing SET preview_filename='link.jpg' WHERE asset_id=?", aid)
    assert client.get(U).json()["preview_bytes"] == 0
    bob = bob_client(client, app)  # another user's preview is not counted for bob
    assert bob.get(U).json() == ZERO


def test_users_and_admin_isolated(client, app):
    client.post("/api/v1/capture?sync=true", json={"text": "admin note"})
    bob = bob_client(client, app)
    assert bob.get(U).json() == ZERO
    bob.post("/api/v1/capture?sync=true", files={"file": ("b.txt", b"b" * 10, "text/plain")})
    jb, ja = bob.get(U, params={"user_id": 1}).json(), client.get(U, params={"user_id": 2}).json()
    assert jb["stashes"] == 1 and jb["files_bytes"] == 10 and ja["stashes"] == 1 and ja["files_bytes"] == 0


def test_auth_and_scopes(client, anon, make_token, app):
    assert anon.get(U).status_code == 401
    assert anon.get(U, headers=bearer("nope")).status_code == 401
    assert anon.get(U, headers=bearer(make_token("read")[0])).status_code == 200
    assert anon.get(U, headers=bearer(make_token("capture:write")[0])).status_code == 403
    assert anon.get(U, headers=bearer(make_token("tags:read")[0])).status_code == 403
    ext = anon.post("/api/v1/extension/pair", json={"code": code(client)}).json()["token"]
    assert anon.get(U, headers=bearer(ext)).status_code in (401, 403)


def test_usage_leaves_no_open_transaction(client, state):
    client.get(U)
    assert not state.repo.conn.in_transaction
