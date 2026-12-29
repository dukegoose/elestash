"""Batch A: nested tags (#22), hidden tags (#25), multi-tag filter (#93), v5 migration."""
import sqlite3

from backend.db import Repo, extract_hashtags
from .test_multiuser import add_user
from .conftest import tagnames


def ids(r):
    assert r.status_code == 200, r.text
    return {i["id"] for i in r.json()["items"]}


def test_hashtag_paths():
    assert extract_hashtags("x #a/b and #c/d/e and http://x/#frag") == ["a/b", "c/d/e"]


def test_nested_capture_and_parent_filter(client, cap):
    a = cap("one #proj/web")
    b = cap("two #proj")
    c = cap("three #projector")
    tags = {t["name"]: t for t in client.get("/api/v1/tags").json()["tags"]}
    assert tags["proj/web"]["parent_id"] == tags["proj"]["id"]
    assert ids(client.get("/api/v1/items?tag=proj")) == {a["id"], b["id"]}  # descendants included, not "projector"
    assert ids(client.get("/api/v1/items?tag=proj/web")) == {a["id"]}


def test_move_tag_and_cycles(client, cap):
    cap("x #a/b/c")
    t = {t["name"]: t["id"] for t in client.get("/api/v1/tags").json()["tags"]}
    assert client.patch(f"/api/v1/tags/{t['a']}", json={"parent_id": t["a/b/c"]}).status_code == 422
    assert client.patch(f"/api/v1/tags/{t['a']}", json={"parent_id": t["a"]}).status_code == 422
    r = client.patch(f"/api/v1/tags/{t['a/b']}", json={"parent_id": None})  # un-nest; descendants follow
    assert r.status_code == 200 and r.json()["name"] == "b"
    names = {x["name"] for x in client.get("/api/v1/tags").json()["tags"]}
    assert {"a", "b", "b/c"} <= names and "a/b" not in names
    assert client.patch(f"/api/v1/tags/{t['a']}", json={"parent_id": t["a/b"]}).status_code == 200  # a -> under b
    names = {x["name"] for x in client.get("/api/v1/tags").json()["tags"]}
    assert {"b", "b/a", "b/c"} <= names and "a" not in names


def test_move_collision_and_cross_user(client, app, cap):
    cap("x #a/b #b")
    t = {t["name"]: t["id"] for t in client.get("/api/v1/tags").json()["tags"]}
    assert client.patch(f"/api/v1/tags/{t['a/b']}", json={"parent_id": None}).status_code == 409
    bob, _ = add_user(client, app)
    bt = bob.post("/api/v1/tags", json={"name": "mine"}).json()
    assert client.patch(f"/api/v1/tags/{t['a']}", json={"parent_id": bt["id"]}).status_code == 404
    assert bob.patch(f"/api/v1/tags/{t['a']}", json={"hidden": True}).status_code == 404


def test_db_refuses_cross_user_parent(client, app, state):
    bob, _ = add_user(client, app)
    bt = bob.post("/api/v1/tags", json={"name": "mine"}).json()
    mine = client.post("/api/v1/tags", json={"name": "x"}).json()
    try:
        state.repo.conn.execute("UPDATE tags SET parent_id=? WHERE id=?", (bt["id"], mine["id"]))
        raise AssertionError("expected abort")
    except sqlite3.IntegrityError:
        pass


def test_hidden_still_applies_and_searches(client, cap):
    a = cap("note about #secret stuff")
    t = {t["name"]: t for t in client.get("/api/v1/tags").json()["tags"]}["secret"]
    assert t["hidden"] == 0 or t["hidden"] is False
    r = client.patch(f"/api/v1/tags/{t['id']}", json={"hidden": True})
    assert r.json()["hidden"]
    assert ids(client.get("/api/v1/items?tag=secret")) == {a["id"]}
    assert "secret" in tagnames(client.get(f"/api/v1/items/{a['id']}").json())
    assert client.patch(f"/api/v1/tags/{t['id']}", json={"hidden": False}).json()["hidden"] in (0, False)


def test_multi_tag_any_all(client, cap):
    a = cap("a #red #blue")
    b = cap("b #red")
    c = cap("c #blue")
    cap("d #green")
    assert ids(client.get("/api/v1/items?tags=red&tags=blue&match=any")) == {a["id"], b["id"], c["id"]}
    assert ids(client.get("/api/v1/items?tags=red&tags=blue&match=all")) == {a["id"]}
    assert ids(client.get("/api/v1/items?tags=red,blue&match=all")) == {a["id"]}
    assert ids(client.get("/api/v1/items?tags=red,blue")) == {a["id"], b["id"], c["id"]}  # default any
    assert ids(client.get("/api/v1/items?tag=red&tags=blue&match=all")) == {a["id"]}  # legacy param merges
    assert client.get("/api/v1/items?tags=red&match=bogus").status_code == 422


def test_multi_tag_all_with_parent(client, cap):
    a = cap("a #p/x #q")
    cap("b #p/x")
    assert ids(client.get("/api/v1/items?tags=p,q&match=all")) == {a["id"]}


def test_v4_upgrade(tmp_path):
    p = tmp_path / "v4.db"
    r = Repo(p)
    uid = r.x("INSERT INTO users(username,password_hash,created_at) VALUES('u','h','t')")
    r.x("INSERT INTO tags(user_id,name,color) VALUES(?,?,?)", uid, "old", "#111111")
    c = r.conn
    c.execute("PRAGMA foreign_keys=OFF")
    c.execute("PRAGMA legacy_alter_table=ON")
    c.execute("DROP TRIGGER tags_parent_same_user_ins")
    c.execute("DROP TRIGGER tags_parent_same_user_upd")
    c.execute("DROP INDEX idx_tags_parent")
    c.execute("CREATE TABLE tags_old(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
              " name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#888888', UNIQUE(user_id, name))")
    c.execute("INSERT INTO tags_old SELECT id,user_id,name,color FROM tags")
    c.execute("DROP TABLE tags")
    c.execute("ALTER TABLE tags_old RENAME TO tags")
    c.execute("PRAGMA user_version=4")
    c.close()
    r2 = Repo(p)
    row = r2.q1("SELECT name,color,parent_id,hidden FROM tags")
    assert (row["name"], row["color"], row["parent_id"], row["hidden"]) == ("old", "#111111", None, 0)
    assert list(tmp_path.glob("*pre-v5*"))
    n = len(list(tmp_path.iterdir()))
    Repo(p)  # second run is a no-op
    assert len(list(tmp_path.iterdir())) == n
