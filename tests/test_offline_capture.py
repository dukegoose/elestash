"""Plan E: idempotent web capture (Idempotency-Key), server instance id, web_captures retention + migration."""
from datetime import UTC, datetime, timedelta

import pytest

from backend.db import Repo

from .test_multiuser import add_user

K = {"Idempotency-Key": "key-1"}
URLS = ("/api/v1/capture", "/api/v1/items")


def count(state):
    return state.repo.q1("SELECT COUNT(*) n FROM items")["n"]


def future(days=1):
    return (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")


def test_no_key_unchanged(client, state):
    for u in URLS:
        assert client.post(u, json={"text": "same"}).status_code == 201
    assert count(state) == 2 and state.repo.q1("SELECT COUNT(*) n FROM web_captures")["n"] == 0


@pytest.mark.parametrize("url", URLS)
def test_replay_json(client, state, url):
    a = client.post(url, json={"text": "hello"}, headers=K)
    b = client.post(url, json={"text": "hello"}, headers=K)
    assert a.status_code == 201 and b.status_code == 200 and b.json()["id"] == a.json()["id"] and count(state) == 1


@pytest.mark.parametrize("url", URLS)
def test_replay_photo_new_boundary(client, state, url):
    f = lambda: {"file": ("a.png", b"\x89PNG\r\n\x1a\nxx", "image/png")}  # noqa: E731
    a = client.post(url, files=f(), data={"text": "pic"}, headers=K)
    b = client.post(url, files=f(), data={"text": "pic"}, headers=K)  # fresh multipart boundary
    assert a.status_code == 201, a.text
    assert b.status_code == 200 and b.json()["id"] == a.json()["id"] and count(state) == 1
    c = client.post(url, files={"file": ("a.png", b"\x89PNG\r\n\x1a\nyy", "image/png")}, data={"text": "pic"}, headers=K)
    assert c.status_code == 409 and count(state) == 1


def test_same_key_different_content(client, state):
    client.post("/api/v1/capture", json={"text": "one"}, headers=K)
    assert client.post("/api/v1/capture", json={"text": "two"}, headers=K).status_code == 409
    assert count(state) == 1


@pytest.mark.parametrize("key", ["", " ", "a b", "x" * 129])
def test_bad_key(client, key):
    assert client.post("/api/v1/capture", json={"text": "x"}, headers={"Idempotency-Key": key}).status_code == 400


def test_deleted_original_not_recreated(client, state):
    a = client.post("/api/v1/capture", json={"text": "gone"}, headers=K).json()
    assert client.delete(f"/api/v1/items/{a['id']}").status_code == 200
    assert client.delete(f"/api/v1/items/{a['id']}/permanent").status_code == 200
    r = client.post("/api/v1/capture", json={"text": "gone"}, headers=K)
    assert r.status_code == 200 and r.json() == {"id": None, "deleted": True, "replayed": True}
    assert count(state) == 0


def test_trashed_original_not_recreated(client, state):
    a = client.post("/api/v1/capture", json={"text": "trash"}, headers=K).json()
    client.delete(f"/api/v1/items/{a['id']}")
    r = client.post("/api/v1/capture", json={"text": "trash"}, headers=K)
    assert r.json()["deleted"] is True and r.json()["id"] == a["id"] and count(state) == 1


def test_replay_after_expiry_passed(client, state):
    when = future()
    a = client.post("/api/v1/capture", json={"text": "e", "expires_at": when}, headers=K).json()
    state.repo.x("UPDATE items SET expires_at=? WHERE id=?", "2000-01-01T00:00:00+00:00", a["id"])
    # the raw expires_at is now in the past relative to a fresh request, but the key is checked first
    b = client.post("/api/v1/capture", json={"text": "e", "expires_at": when}, headers=K)
    assert b.status_code == 200 and b.json()["id"] == a["id"]
    past = client.post("/api/v1/capture", json={"text": "e", "expires_at": "2000-01-01T00:00:00+00:00"}, headers={"Idempotency-Key": "k2"})
    assert past.status_code == 422


def test_expected_target_mismatch(client, state):
    me = client.get("/api/v1/auth/me").json()
    for h in ({"X-Elestash-User-Id": str(me["id"] + 1)}, {"X-Elestash-Instance-Id": "other"}):
        for u in URLS:
            r = client.post(u, json={"text": "x"}, headers={**K, **h})
            assert r.status_code == 409
    assert count(state) == 0
    ok = {"X-Elestash-User-Id": str(me["id"]), "X-Elestash-Instance-Id": me["server_instance_id"]}
    assert client.post("/api/v1/capture", json={"text": "x"}, headers={**K, **ok}).status_code == 201


def test_users_independent(client, app, state):
    bob, _ = add_user(client, app)
    a = client.post("/api/v1/capture", json={"text": "a"}, headers=K)
    b = bob.post("/api/v1/capture", json={"text": "b"}, headers=K)
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]


def test_me_instance_id(client, state):
    a, b = client.get("/api/v1/auth/me").json(), client.get("/api/v1/auth/me").json()
    assert a["offline_capture"] is True and a["server_instance_id"] == b["server_instance_id"] == state.repo.kv_get("server:instance_id")
    assert client.get("/api/v1/settings").json()["offline_capture"] is True


def test_retention_cleanup(client, state):
    client.post("/api/v1/capture", json={"text": "old"}, headers={"Idempotency-Key": "old"})
    client.post("/api/v1/capture", json={"text": "new"}, headers={"Idempotency-Key": "new"})
    state.repo.x("UPDATE web_captures SET created_at=? WHERE capture_key='old'", (datetime.now(UTC) - timedelta(days=91)).isoformat(timespec="seconds"))
    client.post("/api/v1/capture", json={"text": "third"}, headers={"Idempotency-Key": "third"})  # triggers cleanup
    keys = {r["capture_key"] for r in state.repo.q("SELECT capture_key FROM web_captures")}
    assert keys == {"new", "third"}


def test_migration_14_to_15(tmp_path):
    p = tmp_path / "v14.db"
    r = Repo(p)
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep")
    r.conn.execute("DROP TABLE web_captures")
    r.conn.execute("PRAGMA user_version=14")
    r.close()
    r = Repo(p)
    assert r.q1("PRAGMA user_version")["user_version"] == 15 and r.get_item(uid, iid)["title"] == "keep"
    assert r.q1("SELECT COUNT(*) n FROM web_captures")["n"] == 0 and list(tmp_path.glob("v14.db.pre-v15-*.bak"))
    r.x("INSERT INTO web_captures VALUES(?,?,?,?,?)", uid, "k", "f", iid, "2026-01-01T00:00:00+00:00")
    r.x("DELETE FROM items WHERE id=?", iid)
    assert r.q1("SELECT item_id FROM web_captures")["item_id"] is None  # SET NULL keeps the record


def test_fresh_has_table(tmp_path):
    r = Repo(tmp_path / "f.db")
    assert r.q1("SELECT name FROM sqlite_master WHERE name='web_captures'") and r.q1("PRAGMA user_version")["user_version"] == 15
