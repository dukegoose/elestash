"""Batch C: manual order (#28), colours (#29), v7 migration."""
from backend.db import Repo
from backend.service import try_color
from .test_multiuser import add_user

A = "/api/v1"


def order(client, q=""):
    return [i["id"] for i in client.get(f"{A}/items{q}").json()["items"]]


def test_default_order_unchanged_and_reorder(client, cap):
    a, b, c = (cap(t)["id"] for t in ("one", "two", "three"))
    assert order(client) == [c, b, a]
    assert client.post(f"{A}/items/reorder", json={"ids": [a, c, b]}).status_code == 200
    assert order(client) == [a, c, b]
    d = cap("four")["id"]  # new items still land on top
    assert order(client) == [d, a, c, b]
    # reordering a subset leaves the others in place
    client.post(f"{A}/items/reorder", json={"ids": [b, d]})
    assert order(client) == [b, a, c, d]


def test_reorder_pinned_groups_and_isolation(client, app, state, cap):
    a, b, c = (cap(t)["id"] for t in ("one", "two", "three"))
    client.patch(f"{A}/items/{a}", json={"pinned": True})
    client.patch(f"{A}/items/{b}", json={"pinned": True})
    assert order(client)[:2] == [b, a]
    assert client.post(f"{A}/items/reorder", json={"ids": [a, b]}).status_code == 200
    assert order(client) == [a, b, c]
    assert client.post(f"{A}/items/reorder", json={"ids": [a, c]}).status_code == 422  # mixed groups
    assert client.post(f"{A}/items/reorder", json={"ids": [a, a]}).status_code == 422
    bob = add_user(client, app)[1]
    x = state.repo.create_item(bob, title="bob")
    assert client.post(f"{A}/items/reorder", json={"ids": [a, x]}).status_code == 404
    assert client.patch(f"{A}/items/{x}", json={"color": "red"}).status_code == 404


def test_colors(client, cap):
    i = cap("x")["id"]
    r = client.patch(f"{A}/items/{i}", json={"color": "Blue", "color_target": "border"}).json()
    assert (r["color"], r["color_target"]) == ("#2f6fd0", "border")
    r = client.patch(f"{A}/items/{i}", json={"color": "#ABC"}).json()
    assert (r["color"], r["color_target"]) == ("#aabbcc", "card")
    for bad in ("red;x:y", "url(x)", "#12", "expression(1)"):
        assert client.patch(f"{A}/items/{i}", json={"color": bad}).status_code == 422
    r = client.patch(f"{A}/items/{i}", json={"color": ""}).json()
    assert r["color"] is None and r["color_target"] is None


def test_chat_color_command(state, client, cap):
    uid = state.repo.q1("SELECT id FROM users LIMIT 1")["id"]
    i = cap("hello")["id"]
    st = state
    assert try_color(st, uid, "just a note") is None
    assert "Colored" in try_color(st, uid, "color red text")
    assert client.get(f"{A}/items/{i}").json()["color_target"] == "text"
    assert "Colored" in try_color(st, uid, f"/color {i} #00ff00")
    assert try_color(st, uid, "color last nonsense") is None  # invalid value: it's a note, not a command
    assert "cleared" in try_color(st, uid, "color last clear")
    assert client.get(f"{A}/items/{i}").json()["color"] is None
    assert "couldn't" in try_color(st, uid, "color 9999 red")


def test_v6_upgrade(tmp_path):
    p = tmp_path / "v6.db"
    r = Repo(p)
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep")
    r.conn.execute("DROP INDEX idx_items_feed2")
    for c in ("position", "color", "color_target"):
        r.conn.execute(f"ALTER TABLE items DROP COLUMN {c}")
    r.conn.execute("PRAGMA user_version=6")
    r.conn.commit()
    r.close()
    r = Repo(p)
    assert r.get_item(uid, iid)["title"] == "keep" and r.get_item(uid, iid)["position"] is None
    assert r.conn.execute("PRAGMA user_version").fetchone()[0] == 11
    assert list(tmp_path.glob("v6.db.pre-v7-*.bak"))
    r.close()
    n = len(list(tmp_path.glob("*.bak")))
    Repo(p).close()
    assert len(list(tmp_path.glob("*.bak"))) == n


def test_color_prose_is_not_a_command(state, cap):
    uid = state.repo.q1("SELECT id FROM users LIMIT 1")["id"]
    cap("hello")
    for note in ("color theory", "colour palette ideas", "color 12 monkeys", "color last week", "color red text extra"):
        assert try_color(state, uid, note) is None, note


def test_telegram_color_text_saved_and_attachment_not_intercepted(state, client):
    import asyncio
    from backend.connectors.telegram_bot import TelegramConnector
    from .test_connectors import FakeTG, upd
    from backend.service import save_connector_config
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "123:abc", "confirm": True})
    state.repo.set_mappings(1, "telegram", ["42"])
    tg = TelegramConnector(state, client=FakeTG())
    asyncio.run(tg.handle_update(upd("color theory")))
    asyncio.run(tg.handle_update(upd(photo=[{"file_id": "f1", "file_size": 9}], caption="color red")))
    asyncio.run(tg.handle_update(upd(voice={"file_id": "v1"}, caption="color red")))
    items = client.get(f"{A}/items").json()["items"]
    assert len(items) == 3
    assert any(i["body"] == "color theory" for i in items)
    assert sum(len(i["assets"]) for i in items) == 2 and all(not i["color"] for i in items)


async def test_slack_color_text_saved_and_files_not_intercepted(state, client):
    from backend.connectors.slack_bot import SlackConnector
    from backend.service import save_connector_config
    from .test_pairing import FakeSlack, dm, tfile, FILE_URL
    save_connector_config(state, "slack", {"enabled": True, "bot_token": "xoxb-1", "app_token": "xapp-1"})
    sl = SlackConnector(state, client=FakeSlack())
    sl._client.files[FILE_URL] = b"memo text"
    state.repo.x("INSERT INTO connector_maps(kind,external_id,user_id) VALUES('slack','t1:u1',1)")
    await sl.handle_message("T1", dm("color theory"))
    await sl.handle_message("T1", dm("color red", subtype="file_share", files=[tfile()]))
    items = client.get(f"{A}/items").json()["items"]
    assert len(items) == 2 and any(i["body"] == "color theory" for i in items)
    assert sum(len(i["assets"]) for i in items) == 1 and all(not i["color"] for i in items)
