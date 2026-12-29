"""Batch B: pages (#26), bulk cleanup (#91), related items (#92), v6 migration."""
import sqlite3

import pytest

from backend.db import Repo
from .test_multiuser import add_user

A = "/api/v1"


def ids(r):
    assert r.status_code == 200, r.text
    return {i["id"] for i in r.json()["items"]}


@pytest.fixture
def bob(client, app):
    return add_user(client, app)[0]


def test_pages_multi_membership_and_delete_keeps_items(client, cap):
    a, b = cap("alpha"), cap("beta")
    p1 = client.post(f"{A}/pages", json={"name": "Trip"}).json()
    p2 = client.post(f"{A}/pages", json={"name": "Work"}).json()
    assert client.post(f"{A}/pages", json={"name": "trip"}).status_code == 409
    for pid in (p1["id"], p2["id"]):
        assert client.put(f"{A}/pages/{pid}/items/{a['id']}").status_code == 200
    client.put(f"{A}/pages/{p2['id']}/items/{b['id']}")
    assert ids(client.get(f"{A}/items?page={p1['id']}")) == {a["id"]}
    assert ids(client.get(f"{A}/items?page={p2['id']}")) == {a["id"], b["id"]}
    assert {g["name"] for g in client.get(f"{A}/items/{a['id']}").json()["pages"]} == {"Trip", "Work"}
    assert client.get(f"{A}/pages").json()["pages"][1]["count"] == 2
    assert client.delete(f"{A}/pages/{p2['id']}").status_code == 200
    assert client.get(f"{A}/items/{b['id']}").status_code == 200  # item survives
    assert client.delete(f"{A}/pages/{p1['id']}/items/{a['id']}").status_code == 200
    assert ids(client.get(f"{A}/items?page={p1['id']}")) == set()


def test_page_from_capture_text(client, cap):
    it = cap('read this page:Reading and page:"Big Ideas" later')
    assert {g["name"] for g in it["pages"]} == {"Reading", "Big Ideas"}
    assert "page:" not in it["body"]
    assert client.post(f"{A}/capture", json={"text": "page:Solo"}).status_code == 422  # a token alone is not a stash
    api = cap("x", pages=["Reading"])
    assert [g["name"] for g in api["pages"]] == ["Reading"]
    assert len(client.get(f"{A}/pages").json()["pages"]) == 2


def test_page_isolation(client, bob, cap):
    a = cap("mine")
    pid = client.post(f"{A}/pages", json={"name": "Mine"}).json()["id"]
    bi = bob.post(f"{A}/capture?sync=true", json={"text": "bobs"}).json()["id"]
    bp = bob.post(f"{A}/pages", json={"name": "Mine"}).json()["id"]  # same name, own namespace
    assert bob.put(f"{A}/pages/{pid}/items/{bi}").status_code == 404
    assert client.put(f"{A}/pages/{bp}/items/{a['id']}").status_code == 404
    assert client.put(f"{A}/pages/{pid}/items/{bi}").status_code == 404
    assert bob.patch(f"{A}/pages/{pid}", json={"name": "x"}).status_code == 404
    assert bob.delete(f"{A}/pages/{pid}").status_code == 404
    assert bob.get(f"{A}/items?page={pid}").json()["items"] == []


def test_bulk_tag_archive_trash_and_undo(client, cap):
    a, b = cap("one #keep"), cap("two")
    r = client.post(f"{A}/items/bulk", json={"ids": [a["id"], b["id"]], "action": "tag", "tags": ["keep", "new"]})
    assert r.status_code == 200
    undo = r.json()["undo"]
    assert {t["name"] for t in client.get(f"{A}/items/{a['id']}").json()["tags"]} >= {"keep", "new"}
    assert client.post(f"{A}/items/bulk/undo", json={"undo": undo}).status_code == 200
    assert "keep" in {t["name"] for t in client.get(f"{A}/items/{a['id']}").json()["tags"]}  # pre-existing tag kept
    assert "new" not in {t["name"] for t in client.get(f"{A}/items/{a['id']}").json()["tags"]}
    assert "keep" not in {t["name"] for t in client.get(f"{A}/items/{b['id']}").json()["tags"]}

    r = client.post(f"{A}/items/bulk", json={"ids": [a["id"], b["id"]], "action": "archive"})
    assert ids(client.get(f"{A}/items?archived=true")) == {a["id"], b["id"]}
    client.post(f"{A}/items/bulk/undo", json={"undo": r.json()["undo"]})
    assert ids(client.get(f"{A}/items?archived=true")) == set()

    r = client.post(f"{A}/items/bulk", json={"ids": [a["id"], b["id"]], "action": "trash"})
    assert ids(client.get(f"{A}/items?trash=true")) == {a["id"], b["id"]}
    client.post(f"{A}/items/bulk/undo", json={"undo": r.json()["undo"]})
    assert ids(client.get(f"{A}/items?trash=true")) == set()


def test_bulk_atomic_and_cross_user(client, bob, cap):
    a = cap("mine")
    bi = bob.post(f"{A}/capture?sync=true", json={"text": "bobs"}).json()["id"]
    for act in ("trash", "archive", "tag"):
        r = client.post(f"{A}/items/bulk", json={"ids": [a["id"], bi], "action": act, "tags": ["zz"]})
        assert r.status_code == 404
        assert client.post(f"{A}/items/bulk", json={"ids": [a["id"], 99999], "action": act, "tags": ["zz"]}).status_code == 404
    it = client.get(f"{A}/items/{a['id']}").json()
    assert not it["deleted_at"] and not it["archived"] and "zz" not in {t["name"] for t in it["tags"]}
    assert bob.get(f"{A}/items/{bi}").json()["deleted_at"] is None
    assert client.post(f"{A}/items/bulk", json={"ids": list(range(201)), "action": "trash"}).status_code == 422
    bad = [{"id": bi, "archived": True, "deleted_at": None, "added_tags": []}]
    assert client.post(f"{A}/items/bulk/undo", json={"undo": bad}).status_code == 404
    assert bob.get(f"{A}/items/{bi}").json()["archived"] is False


def test_links(client, bob, cap):
    a, b, c = cap("a"), cap("b"), cap("c")
    assert client.post(f"{A}/items/link", json={"ids": [a["id"], b["id"], c["id"]]}).status_code == 200
    assert {i["id"] for i in client.get(f"{A}/items/{b['id']}/related").json()["items"]} == {a["id"], c["id"]}
    assert {i["id"] for i in client.get(f"{A}/items/{a['id']}/related").json()["items"]} == {b["id"], c["id"]}
    assert client.delete(f"{A}/items/{b['id']}/related/{a['id']}").status_code == 200  # either side
    assert {i["id"] for i in client.get(f"{A}/items/{a['id']}/related").json()["items"]} == {c["id"]}
    assert client.delete(f"{A}/items/{a['id']}/related/{b['id']}").status_code == 404
    assert client.post(f"{A}/items/link", json={"ids": [a["id"], a["id"]]}).status_code == 404  # needs two distinct items
    bi = bob.post(f"{A}/capture?sync=true", json={"text": "bobs"}).json()["id"]
    assert client.post(f"{A}/items/link", json={"ids": [a["id"], bi]}).status_code == 404
    assert bob.get(f"{A}/items/{a['id']}/related").status_code == 404
    assert bob.delete(f"{A}/items/{a['id']}/related/{c['id']}").status_code == 404


def test_db_triggers_refuse_cross_user(client, bob, state, cap):
    a = cap("mine")
    bi = bob.post(f"{A}/capture?sync=true", json={"text": "bobs"}).json()["id"]
    pid = bob.post(f"{A}/pages", json={"name": "P"}).json()["id"]
    lo, hi = sorted((a["id"], bi))
    with pytest.raises(sqlite3.IntegrityError):
        state.repo.x("INSERT INTO item_links VALUES(?,?)", lo, hi)
    with pytest.raises(sqlite3.IntegrityError):
        state.repo.x("INSERT INTO item_pages VALUES(?,?)", a["id"], pid)


def test_v5_upgrade(tmp_path):
    p = tmp_path / "v5.db"
    r = Repo(p)
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep")
    for t in ("pages", "item_pages", "item_links"):
        r.conn.execute(f"DROP TABLE {t}")
    r.conn.execute("PRAGMA user_version=5")
    r.conn.commit()
    r.close()
    r = Repo(p)
    assert r.get_item(uid, iid)["title"] == "keep"
    assert r.conn.execute("PRAGMA user_version").fetchone()[0] == 11
    assert list(tmp_path.glob("v5.db.pre-v6-*.bak"))
    assert r.list_pages(uid) == []
    r.close()
    n = len(list(tmp_path.glob("*.bak")))
    Repo(p).close()
    assert len(list(tmp_path.glob("*.bak"))) == n  # second run is a no-op


def test_link_count_and_linked_to_filter(client, bob, cap):
    a, b, c, d = cap("a"), cap("b"), cap("c"), cap("d")
    client.post(f"{A}/items/link", json={"ids": [b["id"], a["id"]]})  # stored a<b whichever order given
    client.post(f"{A}/items/link", json={"ids": [c["id"], a["id"]]})
    cnt = {i["id"]: i["link_count"] for i in client.get(f"{A}/items").json()["items"]}
    assert cnt == {a["id"]: 2, b["id"]: 1, c["id"]: 1, d["id"]: 0}
    assert ids(client.get(f"{A}/items?linked_to={a['id']}")) == {b["id"], c["id"]}  # not the source, not d
    assert ids(client.get(f"{A}/items?linked_to={c['id']}")) == {a["id"]}  # other direction
    assert ids(client.get(f"{A}/items?linked_to={d['id']}")) == set()
    p1 = [i["id"] for i in client.get(f"{A}/items?linked_to={a['id']}&limit=1").json()["items"]]
    p2 = [i["id"] for i in client.get(f"{A}/items?linked_to={a['id']}&limit=1&offset=1").json()["items"]]
    assert len(p1) == len(p2) == 1 and set(p1 + p2) == {b["id"], c["id"]}
    # archived stays linked (like /related); trashed drops out of both count and filter
    client.patch(f"{A}/items/{b['id']}", json={"archived": True})
    assert ids(client.get(f"{A}/items?linked_to={a['id']}")) == {b["id"], c["id"]}
    client.delete(f"{A}/items/{c['id']}")
    assert ids(client.get(f"{A}/items?linked_to={a['id']}")) == {b["id"]}
    assert ids(client.get(f"{A}/items?linked_to={a['id']}&trash=true")) == set()
    assert client.get(f"{A}/items/{a['id']}").json()["link_count"] == 1
    client.post(f"{A}/items/{c['id']}/restore")
    assert client.get(f"{A}/items/{a['id']}").json()["link_count"] == 2
    client.delete(f"{A}/items/{a['id']}/related/{b['id']}")
    assert ids(client.get(f"{A}/items?linked_to={a['id']}")) == {c["id"]}
    # another user can neither see counts nor filter by my item
    bi = bob.post(f"{A}/capture?sync=true", json={"text": "bobs"}).json()["id"]
    assert ids(bob.get(f"{A}/items?linked_to={a['id']}")) == set()
    assert bob.get(f"{A}/items").json()["items"][0]["link_count"] == 0
    assert ids(bob.get(f"{A}/items?linked_to={bi}")) == set()
