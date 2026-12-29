import asyncio
import sqlite3

from backend.chatcmd import try_command
from backend.db import Repo
from .conftest import tagnames
from .test_multiuser import add_user

A = "/api/v1"


def lists(client):
    return [i for i in client.get(f"{A}/items").json()["items"] if i["kind"] == "checklist"]


def test_createlist_and_plain_add(state, client):
    st = state
    assert "Groceries" in try_command(st, 1, "telegram", "#createlist Groceries")
    assert len(lists(client)) == 1
    assert try_command(st, 1, "telegram", "#createlist groceries")  # case-insensitive: no duplicate
    assert len(lists(client)) == 1
    assert try_command(st, 1, "slack", "add eggs to my grocery list") is not None  # creates "grocery"
    assert try_command(st, 1, "slack", "Add milk and bread to my GROCERIES list") is not None
    ls = {i["title"].lower(): i for i in lists(client)}
    assert [c["text"] for c in ls["groceries"]["checklist"]] == ["milk", "bread"]
    assert [c["text"] for c in ls["grocery"]["checklist"]] == ["eggs"]
    assert try_command(st, 1, "telegram", "remember to add this to nothing") is None


def test_lists_isolated_per_user(state, client, app):
    bob, bid = add_user(client, app)
    try_command(state, 1, "telegram", "#createlist Todo")
    try_command(state, bid, "telegram", "add x to my todo list")
    assert len(lists(client)) == 1 and lists(client)[0]["checklist"] == []
    assert len(lists(bob)) == 1 and len(lists(bob)[0]["checklist"]) == 1


def test_followup_tag_page_color(state, client, cap):
    from backend.service import capture_item
    it = capture_item(state, 1, text="call dentist", source="telegram", sync=True)
    assert try_command(state, 1, "telegram", "#health") and try_command(state, 1, "telegram", "page:Errands")
    assert try_command(state, 1, "telegram", "red")
    got = client.get(f"{A}/items/{it['id']}").json()
    assert "health" in tagnames(got) and [p["name"] for p in got["pages"]] == ["Errands"] and got["color"]
    assert try_command(state, 1, "slack", "#nope") is None  # different chat: no last item
    assert try_command(state, 1, "telegram", "hello there") is None
    state.repo.kv_set("last:1:telegram", {"id": it["id"], "at": 0})  # expired
    assert try_command(state, 1, "telegram", "#late") is None


def test_followup_other_user_item_untouched(state, client, app):
    bob, bid = add_user(client, app)
    from backend.service import capture_item
    it = capture_item(state, 1, text="mine", source="telegram", sync=True)
    state.repo.kv_set(f"last:{bid}:telegram", {"id": it["id"], "at": 9e12})
    assert try_command(state, bid, "telegram", "#x") in (None, "I couldn't find that item.")
    assert "x" not in tagnames(client.get(f"{A}/items/{it['id']}").json())


def test_keyword_auto_tags_and_suggestions(client, cap):
    t = client.post(f"{A}/tags", json={"name": "home/garden", "trigger_keywords": ["Rake", "compost"]}).json()
    assert t["trigger_keywords"] == ["rake", "compost"]
    client.post(f"{A}/tags", json={"name": "travel"})
    i = cap("need a new rake and some Travel insurance")
    tags = {x["name"]: x["auto"] for x in i["tags"]}
    assert tags["home/garden"] and tags["travel"]
    assert client.patch(f"{A}/tags/{t['id']}", json={"trigger_keywords": []}).json()["trigger_keywords"] == []


def test_suggestions_accept_ignore(client, cap):
    a = cap("pasta recipe with tomato sauce", tags=["cooking"])
    client.post(f"{A}/pages", json={"name": "Kitchen"})
    pid = client.get(f"{A}/pages").json()["pages"][0]["id"]
    client.put(f"{A}/pages/{pid}/items/{a['id']}")
    b = cap("pasta recipe with tomato sauce and basil call chef tomorrow")
    s = client.get(f"{A}/items/{b['id']}/suggestions").json()
    assert "cooking" in [x["name"] for x in s["tags"]] and "Kitchen" in [x["name"] for x in s["pages"]]
    assert s["reminder"] and s["reminder"]["due_at"]
    for k, n in (("tag", "cooking"), ("page", "Kitchen"), ("reminder", "")):
        assert client.post(f"{A}/items/{b['id']}/suggestions/ignore", json={"kind": k, "name": n}).status_code == 200
    s = client.get(f"{A}/items/{b['id']}/suggestions").json()
    assert not s["tags"] and not s["pages"] and s["reminder"] is None
    assert client.get(f"{A}/items/{b['id']}").json()["meta"]["ignored_suggestions"]
    plain = cap("buy milk")
    assert client.get(f"{A}/items/{plain['id']}/suggestions").json()["reminder"] is None


def test_suggestions_isolated(client, app, cap):
    bob, _ = add_user(client, app)
    i = cap("x")
    assert bob.get(f"{A}/items/{i['id']}/suggestions").status_code == 404
    assert bob.post(f"{A}/items/{i['id']}/suggestions/ignore", json={"kind": "tag", "name": "a"}).status_code == 404


def mk_list(client):
    r = client.post(f"{A}/capture?sync=true", json={"text": "- [ ] a\n- [ ] b", "kind": "checklist"}).json()
    return r["id"], r["checklist"]


def test_subitems(client, app):
    iid, rows = mk_list(client)
    r = client.post(f"{A}/items/{iid}/checklist", json={"text": "sub", "parent_id": rows[0]["id"]})
    assert r.status_code == 201
    sub = [c for c in r.json()["checklist"] if c["parent_id"]]
    assert len(sub) == 1 and sub[0]["parent_id"] == rows[0]["id"]
    # one level only
    assert client.post(f"{A}/items/{iid}/checklist", json={"text": "deep", "parent_id": sub[0]["id"]}).status_code == 422
    # parent from another list / user
    other, orows = mk_list(client)
    assert client.post(f"{A}/items/{iid}/checklist", json={"text": "x", "parent_id": orows[0]["id"]}).status_code == 422
    bob, _ = add_user(client, app)
    assert bob.post(f"{A}/items/{iid}/checklist", json={"text": "x"}).status_code == 404
    # deleting a parent removes its sub-items
    left = client.delete(f"{A}/items/{iid}/checklist/{rows[0]['id']}").json()["checklist"]
    assert [c["text"] for c in left] == ["b"]


def test_subitem_db_triggers(state, client):
    r = state.repo
    i1 = r.create_item(1, title="l1", kind="checklist", checklist=["a"])
    i2 = r.create_item(1, title="l2", kind="checklist", checklist=["b"])
    a, b = r.checklist(1, i1)[0]["id"], r.checklist(1, i2)[0]["id"]
    try:
        r.x("INSERT INTO checklist_items(item_id,text,parent_id) VALUES(?,?,?)", i1, "bad", b)
        raise AssertionError("cross-item parent allowed")
    except sqlite3.IntegrityError:
        pass


def test_convert_back_keeps_subitems_indented(client):
    iid, rows = mk_list(client)
    client.post(f"{A}/items/{iid}/checklist", json={"text": "sub", "parent_id": rows[0]["id"]})
    n = client.post(f"{A}/items/{iid}/convert", json={"to": "note"}).json()
    assert "- a\n  - sub\n- b" in n["body"]


def test_v8_upgrade(tmp_path):
    p = tmp_path / "old.db"
    r = Repo(p)
    r.conn.execute("PRAGMA user_version=7")
    for o in ("TRIGGER checklist_sub_same_item_ins", "TRIGGER checklist_sub_same_item_upd", "INDEX idx_checklist_parent"):
        r.conn.execute(f"DROP {o}")
    r.conn.execute("ALTER TABLE checklist_items DROP COLUMN parent_id")
    r.conn.execute("ALTER TABLE tags DROP COLUMN trigger_keywords")
    r.conn.commit()
    r.conn.close()
    r = Repo(p)
    assert {x[1] for x in r.conn.execute("PRAGMA table_info(checklist_items)")} >= {"parent_id"}
    assert r.conn.execute("PRAGMA user_version").fetchone()[0] >= 8
    assert list(tmp_path.glob("old.db.pre-v8-*.bak"))
    r.conn.close()
    Repo(p)  # second run is a no-op


def test_telegram_followup_and_normal_capture(state, client):
    from backend.connectors.telegram_bot import TelegramConnector
    from backend.service import save_connector_config
    from .test_connectors import FakeTG, upd
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "123:abc", "confirm": True})
    state.repo.set_mappings(1, "telegram", ["42"])
    tg = TelegramConnector(state, client=FakeTG())
    for t in ("ordinary words here", "#later", "#createlist Chores", "add vacuum to my chores list"):
        asyncio.run(tg.handle_update(upd(t)))
    items = client.get(f"{A}/items").json()["items"]
    note = next(i for i in items if i["body"] == "ordinary words here")
    assert "later" in tagnames(note)
    chores = next(i for i in items if i["title"] == "Chores")
    assert [c["text"] for c in chores["checklist"]] == ["vacuum"]
    assert len(items) == 2
