"""Chat pairing codes, per-user routing for Telegram/Slack, the Slack connector (mocked clients), v2->v3 migration."""
import asyncio
import json
import sqlite3

import pytest

from backend import security
from backend.connectors import slack_bot
from backend.connectors.slack_bot import SlackConnector, clean, slack_url
from backend.connectors.telegram_bot import TelegramConnector
from backend.db import Repo
from backend.service import connector_config, pairing_code_in, save_connector_config

from .conftest import tagnames
from .test_connectors import FakeTG, upd
from .test_multiuser import add_user

run = asyncio.run


def gen(c):
    r = c.post("/api/v1/settings/pairing-code")
    assert r.status_code == 200, r.text
    return r.json()["code"]


def texts(c):
    return [i["body"] or i["title"] for i in c.get("/api/v1/items").json()["items"]]


def expire(state):
    state.repo.x("UPDATE pairing_codes SET expires_at='2000-01-01T00:00:00+00:00'")


@pytest.fixture
def bob(client, app):
    return add_user(client, app)[0]


@pytest.fixture
def tg(state, client):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "123:abc", "confirm": True})
    bot = TelegramConnector(state, client=FakeTG())
    bot.fake = bot._client
    return bot


def tupd(text, uid, chat_type="private"):
    u = upd(text, uid=uid)
    u["message"]["chat"]["type"] = chat_type
    return u


# ---------- codes & Settings API ----------
def test_code_stored_hashed_and_replaced(client, state):
    c1 = gen(client).replace("-", "")
    row = state.repo.q1("SELECT * FROM pairing_codes")
    assert c1 not in json.dumps(row) and row["code_hash"] == security.hash_token(c1)
    c2 = gen(client).replace("-", "")
    assert len(state.repo.q("SELECT * FROM pairing_codes")) == 1  # new code replaces the unused one
    assert state.repo.consume_pairing_code(security.hash_token(c1), "telegram", "1") == "invalid"
    assert state.repo.consume_pairing_code(security.hash_token(c2), "telegram", "1") == "ok"
    assert state.repo.consume_pairing_code(security.hash_token(c2), "telegram", "2") == "invalid"  # single use


def test_code_api_needs_session_and_is_limited(client, anon, make_token):
    assert anon.post("/api/v1/settings/pairing-code").status_code == 401
    tok, _ = make_token("admin")
    h = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/v1/settings/pairing-code", headers=h).status_code == 403
    assert client.get("/api/v1/settings/linked-accounts", headers=h).status_code == 403
    codes = [client.post("/api/v1/settings/pairing-code").status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_pairing_code_parsing():
    assert pairing_code_in("abcd-efgh") == "ABCDEFGH" and pairing_code_in("/start abcd-efgh") == "ABCDEFGH"
    assert pairing_code_in("/start@my_bot ABCDEFGH") == "ABCDEFGH"
    for bad in ("", "/start", "hello there", "ABCD-EFG0", "ABCDEFGHJ", "buy ABCDEFGH milk"):
        assert pairing_code_in(bad) is None


# ---------- Telegram ----------
def test_telegram_pairing_routes_to_own_library(tg, client, bob):
    code = gen(bob)
    assert "Linked" in run(tg.handle_update(tupd(code, 777)))
    assert run(tg.handle_update(tupd("bob's private note", 777))).startswith("Saved")
    assert texts(bob) == ["bob's private note"] and texts(client) == []  # never the admin's library
    assert bob.get("/api/v1/settings/linked-accounts").json()["accounts"] == [{"kind": "telegram", "external_id": "777"}]
    assert client.get("/api/v1/settings/linked-accounts").json()["accounts"] == []


def test_telegram_start_with_code_and_code_reuse(tg, client, bob):
    code = gen(bob)
    assert "Linked" in run(tg.handle_update(tupd(f"/start {code}", 777)))
    r = run(tg.handle_update(tupd(code, 888)))  # same code from another account
    assert "invalid" in r and run(tg.handle_update(tupd("hi", 888))) is None
    assert not state_linked(tg.state, "888")


def state_linked(state, ext):
    return state.repo.mapped_user("telegram", ext)


def test_telegram_expired_code_fails(tg, state, bob):
    code = gen(bob)
    expire(state)
    assert "invalid" in run(tg.handle_update(tupd(code, 777)))
    assert run(tg.handle_update(tupd("x", 777))) is None


def test_telegram_pairing_only_in_private_chats_and_unlinked_ignored(tg, state, bob):
    code = gen(bob)
    assert run(tg.handle_update(tupd(code, 777, "group"))) is None
    assert run(tg.handle_update(upd(code, uid=777))) is None  # no chat type at all
    edited = {"update_id": 2, "edited_message": tupd(code, 777)["message"]}
    assert run(tg.handle_update(edited)) is None
    assert run(tg.handle_update(tupd("just chatting", 777))) is None and tg.fake.sent == []
    assert "Linked" in run(tg.handle_update(tupd(code, 777)))  # code still valid: nothing above consumed it


def test_telegram_pairing_rate_limits(tg, state, bob):
    for _ in range(5):
        assert "invalid" in run(tg.handle_update(tupd("ABCDEFGH", 777)))
    code = gen(bob)
    assert "Too many" in run(tg.handle_update(tupd(code, 777)))  # this sender is locked out, even with a real code
    assert "Linked" in run(tg.handle_update(tupd(code, 778)))  # others are not
    # global limit: wrong guesses from many different senders
    for i in range(30 - 5):
        run(tg.handle_update(tupd("ABCDEFGH", 1000 + i)))
    assert "Too many" in run(tg.handle_update(tupd(gen(bob), 9999)))


def test_code_cannot_take_over_linked_chat(tg, state, client, app, bob):
    carol, cid = add_user(client, app, "carol")
    state.repo.set_mappings(cid, "telegram", ["42"])
    state.repo.set_mappings(1, "telegram", ["43"])
    code = gen(bob)
    # a chat linked to an active user just saves the text as a note: the code is never consumed, nothing is re-linked
    assert run(tg.handle_update(tupd(code, 43))).startswith("Saved") and state.repo.mapped_user("telegram", 43)["id"] == 1
    assert state.repo.q1("SELECT 1 x FROM pairing_codes") is not None
    # a chat still linked to a *disabled* user is not silently re-assigned either
    client.post(f"/api/v1/users/{cid}/disable")
    assert "already linked" in run(tg.handle_update(tupd(code, 42)))
    assert state.repo.q1("SELECT user_id FROM connector_maps WHERE external_id='42'")["user_id"] == cid
    assert state.repo.q1("SELECT 1 x FROM pairing_codes") is not None  # not spent


def test_existing_admin_mapping_still_works_with_pairing(tg, state, client, bob):
    state.repo.set_mappings(1, "telegram", ["42"])
    run(tg.handle_update(tupd(gen(bob), 777)))
    run(tg.handle_update(tupd("from admin", 42)))
    run(tg.handle_update(tupd("from bob", 777)))
    assert texts(client) == ["from admin"] and texts(bob) == ["from bob"]
    assert state.repo.mappings(1)["telegram"] == ["42"]


def test_unlink(tg, client, bob):
    run(tg.handle_update(tupd(gen(bob), 777)))
    assert client.delete("/api/v1/settings/linked-accounts/telegram/777").status_code == 404  # not the admin's
    assert bob.delete("/api/v1/settings/linked-accounts/telegram/777").status_code == 200
    assert bob.delete("/api/v1/settings/linked-accounts/telegram/777").status_code == 404
    assert run(tg.handle_update(tupd("after unlink", 777))) is None and texts(bob) == []


def test_disabled_user_cannot_pair(tg, client, bob, state):
    code = gen(bob)
    client.post(f"/api/v1/users/{state.repo.get_user_by_name('bob')['id']}/disable")
    assert "invalid" in run(tg.handle_update(tupd(code, 777)))


# ---------- Slack ----------
class FakeSlack:
    def __init__(self):
        self.posts, self.ephemeral, self.downloads, self.files = [], [], [], {}

    async def api(self, method, **p):
        assert method == "chat.postMessage"
        self.posts.append((p["channel"], p["text"]))

    async def download(self, url, name, size):
        self.downloads.append(url)
        return name, self.files[url]

    async def respond(self, url, text):
        self.ephemeral.append((url, text))


@pytest.fixture
def sl(state, client):
    save_connector_config(state, "slack", {"enabled": True, "bot_token": "xoxb-1", "app_token": "xapp-1"})
    bot = SlackConnector(state, client=FakeSlack())
    bot.fake = bot._client
    return bot


def dm(text="", user="U1", **extra):
    return {"type": "message", "channel_type": "im", "user": user, "channel": "D1", "text": text, **extra}


FILE_URL = "https://files.slack.com/files-pri/T1-F1/download/memo.txt"


def tfile(url=FILE_URL, size=9, name="memo.txt"):
    return {"name": name, "size": size, "url_private_download": url}


async def test_slack_dm_pairing_text_link_and_file(sl, client, bob):
    assert await sl.handle_message("T1", dm("hello")) is None  # unlinked: ignored
    assert await sl.handle_message("T1", dm("ABCD-EFGH")) is not None and sl.fake.posts[-1][1].startswith("That code is invalid")
    sl.fake.posts.clear()
    assert "Linked" in await sl.handle_message("T1", dm(gen(bob)))
    assert (await sl.handle_message("T1", dm("buy milk #errands"))).startswith("Saved")
    await sl.handle_message("T1", dm("<https://example.org/a?x=1&amp;y=2|read this>"))
    sl.fake.files[FILE_URL] = b"memo text"
    await sl.handle_message("T1", dm("", subtype="file_share", files=[tfile()]))
    items = bob.get("/api/v1/items").json()["items"]
    assert len(items) == 3 and texts(client) == []
    by = {i["kind"]: i for i in items}
    assert tagnames(by["note"]) == {"slack", "note", "errands"}
    assert by["link"]["url"] == "https://example.org/a?x=1&y=2" and "slack" in tagnames(by["link"])
    assert by["file"]["assets"][0]["filename"] == "memo.txt" and "slack" in tagnames(by["file"])
    assert sl.fake.downloads == [FILE_URL] and all(ch == "D1" for ch, _ in sl.fake.posts)


async def test_slack_ignores_bots_edits_and_non_dms(sl, state, client):
    state.repo.set_mappings(1, "telegram", ["1"])
    state.repo.x("INSERT INTO connector_maps(kind,external_id,user_id) VALUES('slack','t1:u1',1)")
    for ev in (dm("x", bot_id="B1"), dm("x", subtype="bot_message"), dm("x", subtype="message_changed"),
               dm("x", subtype="message_deleted"), {**dm("x"), "channel_type": "channel"}, {**dm("x"), "user": None}):
        assert await sl.handle_message("T1", ev) is None
    assert await sl.handle_message(None, dm("x")) is None
    assert texts(client) == [] and sl.fake.posts == []
    assert (await sl.handle_message("T1", dm("real"))).startswith("Saved")


async def test_slack_other_workspace_user_is_a_different_account(sl, state, client):
    state.repo.x("INSERT INTO connector_maps(kind,external_id,user_id) VALUES('slack','t1:u1',1)")
    assert await sl.handle_message("T2", dm("x")) is None


async def test_slack_file_security(sl, state, client):
    state.repo.x("INSERT INTO connector_maps(kind,external_id,user_id) VALUES('slack','t1:u1',1)")
    for url in ("https://evil.example/f.txt", "http://files.slack.com/f.txt", "https://files.slack.com.evil.io/f.txt",
                "https://files.slack.com@evil.io/f.txt", "https://files.slack.com:8443/f.txt"):
        assert "Couldn't save" in await sl.handle_message("T1", dm("", files=[tfile(url)]))
    assert sl.fake.downloads == []  # the bot token is never sent anywhere else
    big = tfile(size=5 * 1024 * 1024)  # test limit is 1 MB
    assert "too large" in await sl.handle_message("T1", dm("", files=[big]))
    sl.fake.files[FILE_URL] = b"MZ"
    assert "not allowed" in await sl.handle_message("T1", dm("", files=[tfile(name="evil.exe")]))
    assert "too many" in await sl.handle_message("T1", dm("", files=[tfile()] * 11))
    assert texts(client) == []


async def test_slack_shortcut(sl, state, client, bob):
    pay = {"type": "message_action", "callback_id": "stash_in_elestash", "team": {"id": "T1"}, "user": {"id": "U9"},
           "channel": {"id": "C1"}, "response_url": "https://hooks.slack.com/actions/T1/1/x",
           "message": {"text": "<https://example.org/doc>", "ts": "1.2"}}
    assert (await sl.handle_shortcut(pay)).startswith("Your Slack account isn't linked")  # unlinked: nothing saved
    assert texts(bob) == [] and texts(client) == []
    await sl.handle_message("T1", dm(gen(bob), user="U9"))
    sl.fake.posts.clear()
    assert (await sl.handle_shortcut(pay)).startswith("Saved")
    item = bob.get("/api/v1/items").json()["items"][0]
    assert item["url"] == "https://example.org/doc" and {"slack", "link"} <= tagnames(item) and texts(client) == []
    url, reply = sl.fake.ephemeral[-1]
    assert url.startswith("https://hooks.slack.com/") and "example.org" not in reply and sl.fake.posts == []  # private, no content, no channel post
    sl.fake.files[FILE_URL] = b"memo text"
    await sl.handle_shortcut({**pay, "message": {"text": "", "files": [tfile()]}})
    assert any(a["filename"] == "memo.txt" for i in bob.get("/api/v1/items").json()["items"] for a in i["assets"])
    assert (await sl.handle_shortcut({**pay, "message": {"text": ""}})).startswith("Nothing")
    assert await sl.handle_shortcut({**pay, "callback_id": "other"}) is None
    assert await sl.handle_shortcut({**pay, "type": "block_actions"}) is None
    await sl.handle_shortcut({**pay, "response_url": "https://evil.example/x"})
    assert sl.fake.ephemeral[-1][0] is None  # untrusted response_url is dropped


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(json.loads(m))


async def test_slack_envelopes_ack_first_dedupe_and_reconnect(sl, state, client, bob):
    await sl.handle_message("T1", dm(gen(bob)))
    ws, order = FakeWS(), []
    orig = sl.handle_message

    async def spy(team, ev):
        order.append(("handled", list(ws.sent)))  # the ack must already be out
        return await orig(team, ev)
    sl.handle_message = spy
    env = {"type": "events_api", "envelope_id": "e1", "payload": {"event_id": "Ev1", "team_id": "T1", "event": dm("once")}}
    assert await sl.handle_envelope(ws, env) is False
    await sl.handle_envelope(ws, {**env, "envelope_id": "e2"})  # Slack re-delivery of the same event
    await sl.drain()
    assert [a["envelope_id"] for a in ws.sent] == ["e1", "e2"] and len(order) == 1 and {"envelope_id": "e1"} in order[0][1]
    assert texts(bob) == ["once"]
    await sl.handle_envelope(ws, {"type": "interactive", "envelope_id": "e3", "payload": {"type": "message_action"}})
    await sl.drain()
    assert await sl.handle_envelope(ws, {"type": "disconnect", "reason": "refresh_requested"}) is True


async def test_slack_session_connects_acks_and_reconnects_on_disconnect(sl, state, bob, monkeypatch):
    envs = [{"type": "hello"}, {"type": "events_api", "envelope_id": "e1", "payload": {"event_id": "E", "team_id": "T1", "event": dm("hi")}},
            {"type": "disconnect"}]
    ws, urls = FakeWS(), []

    class Conn:
        def __init__(self, url):
            urls.append(url)

        async def __aenter__(self):
            ws.recv = self.recv
            return ws

        async def __aexit__(self, *a):
            return False

        async def recv(self):
            return json.dumps(envs.pop(0))
    monkeypatch.setattr(slack_bot, "connect", Conn)

    async def api(method, token=None, **p):
        assert method == "apps.connections.open" and token == "xapp-1"
        return {"url": "wss://wss-primary.slack.com/link/?ticket=t"}
    monkeypatch.setattr(sl, "api", api)
    await sl._session(connector_config(state, "slack"))
    assert ws.sent == [{"envelope_id": "e1"}] and urls == ["wss://wss-primary.slack.com/link/?ticket=t"]

    async def bad(method, token=None, **p):
        return {"url": "wss://evil.example/x"}
    monkeypatch.setattr(sl, "api", bad)
    with pytest.raises(RuntimeError):
        await sl._session(connector_config(state, "slack"))


def test_slack_helpers():
    assert slack_url("https://files.slack.com/a/b", "files.slack.com")
    assert not slack_url("https://files.slack.com:99999999/a", "files.slack.com")
    assert clean("&lt;hi&gt; <https://a.io|a> <http://b.io>") == "<hi> https://a.io http://b.io"


def test_slack_settings_tokens_encrypted_and_validated(client, state, bob):
    r = client.put("/api/v1/settings/connectors/slack", json={"enabled": True, "bot_token": "xoxb-SECRET1", "app_token": "xapp-SECRET2"})
    assert r.status_code == 200 and r.json()["bot_token_set"] and r.json()["app_token_set"] and "SECRET" not in r.text
    assert "SECRET" not in json.dumps(state.repo.kv_get("connector:slack"))
    assert connector_config(state, "slack")["bot_token"] == "xoxb-SECRET1"
    assert "SECRET" not in client.get("/api/v1/settings").text
    assert client.put("/api/v1/settings/connectors/slack", json={"bot_token": "xapp-wrong"}).status_code == 422
    assert bob.put("/api/v1/settings/connectors/slack", json={"enabled": True}).status_code == 403
    assert "connectors" not in bob.get("/api/v1/settings").json()
    assert SlackConnector(state).name == "slack" and connector_config(state, "slack")["confirm"] is True
    fresh = client.get("/api/v1/settings").json()["connectors"]["slack"]
    assert fresh["enabled"] is True


def test_slack_off_by_default(state):
    assert connector_config(state, "slack")["enabled"] is False


# ---------- migration v2 -> v3 ----------
def test_v2_to_v3_migration_backs_up_first(tmp_path):
    p = tmp_path / "x.db"
    r = Repo(p)
    r.create_user("a", "h", admin=True)
    r.conn.execute("DROP TABLE pairing_codes")
    r.conn.execute("PRAGMA user_version=2")
    r.close()
    r2 = Repo(p)
    assert r2.q("SELECT username FROM users") == [{"username": "a"}] and r2.q("SELECT * FROM pairing_codes") == []
    baks = list(tmp_path.glob("x.db.pre-v3-*.bak"))
    assert len(baks) == 1
    b = sqlite3.connect(baks[0])
    assert b.execute("PRAGMA user_version").fetchone()[0] == 2 and b.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    Repo(p)  # re-run is a no-op
    assert len(list(tmp_path.glob("*.bak"))) == 1
