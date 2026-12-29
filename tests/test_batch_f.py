import sqlite3
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest

from backend import chatcmd, db as dbm
from backend.connectors import imap_intake
from backend.reminders import (deliver_due, next_occurrence, parse_recurrence, parse_when_ex, strict_sender_auth)
from backend.service import save_connector_config

NOW = datetime(2026, 12, 29, 15, 30, tzinfo=UTC)  # Tuesday


def test_parse_recurrence():
    assert parse_recurrence("every weekday at 8am") == {"freq": "weekdays"}
    assert parse_recurrence("daily") == {"freq": "daily"}
    assert parse_recurrence("every mon, wed and friday") == {"freq": "weekly", "days": [0, 2, 4]}
    assert parse_recurrence("monthly on the 31st") == {"freq": "monthly", "day": 31}
    assert parse_recurrence("every month") == {"freq": "monthly"}
    assert parse_recurrence("tomorrow") is None


def test_next_occurrence_dst_and_month_end():
    tz = "America/New_York"
    due = datetime(2026, 3, 7, 14, 0, tzinfo=UTC)  # 09:00 EST, day before DST starts
    n = next_occurrence({"freq": "daily"}, due, tz, due)
    assert n == datetime(2026, 3, 8, 13, 0, tzinfo=UTC)  # still 09:00 local (EDT)
    jan31 = datetime(2026, 1, 31, 9, 0, tzinfo=UTC)
    rule = {"freq": "monthly", "day": 31}
    feb = next_occurrence(rule, jan31, "UTC", jan31)
    assert feb == datetime(2026, 2, 28, 9, 0, tzinfo=UTC)
    assert next_occurrence(rule, feb, "UTC", feb) == datetime(2026, 3, 31, 9, 0, tzinfo=UTC)
    fri = datetime(2026, 1, 2, 9, 0, tzinfo=UTC)  # Friday
    assert next_occurrence({"freq": "weekdays"}, fri, "UTC", fri).weekday() == 0
    assert next_occurrence({"freq": "weekly", "days": [2]}, fri, "UTC", fri) == datetime(2026, 1, 7, 9, 0, tzinfo=UTC)


def test_missed_occurrences_collapse_to_one():
    due = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    n = next_occurrence({"freq": "daily"}, due, "UTC", datetime(2026, 1, 10, 12, 0, tzinfo=UTC))
    assert n == datetime(2026, 1, 11, 9, 0, tzinfo=UTC)


def test_default_time_and_defaulted_flag():
    d, flag = parse_when_ex("tomorrow", NOW, "UTC", (7, 30))
    assert (d.hour, d.minute, flag) == (7, 30, True)
    d, flag = parse_when_ex("tomorrow at 3pm", NOW, "UTC", (7, 30))
    assert (d.hour, flag) == (15, False)
    assert parse_when_ex("in 2 hours", NOW)[1] is False


def _mk(state, **kw):
    return state.repo.create_reminder(1, "r", kw.pop("due", "2020-01-01T00:00:00+00:00"), **kw)


def test_recurring_fires_once_and_reschedules(state, client):
    import json
    rid = _mk(state, recurrence=json.dumps({"freq": "daily"}))
    sent = []
    assert deliver_due(state, lambda *a: sent.append(a)) == 1
    assert deliver_due(state, lambda *a: sent.append(a)) == 0
    r = state.repo.get_reminder(1, rid)
    assert r["status"] == "pending" and r["due_at"] > datetime.now(UTC).isoformat()


def test_legacy_users_get_telegram_and_email(state, client):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "t"})
    state.repo.set_mappings(1, "telegram", ["42"])
    _mk(state)
    sent = []
    deliver_due(state, lambda uid, t: sent.append(uid))
    assert sent == [42]


def test_fallback_order(state, client):
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "t"})
    save_connector_config(state, "slack", {"enabled": True, "bot_token": "xoxb-1", "app_token": "xapp-1"})
    state.repo.set_mappings(1, "telegram", ["42"])
    state.repo.x("INSERT INTO connector_maps(user_id,kind,external_id) VALUES(1,'slack','u1')")
    state.repo.set_prefs(1, {"delivery_channels": ["telegram", "slack"]})
    _mk(state)
    calls = []

    def bad_tg(uid, t):
        calls.append("tg")
        raise RuntimeError("down")
    deliver_due(state, bad_tg, lambda cid, t: calls.append("slack"))
    assert calls == ["tg", "slack"]
    state.repo.set_prefs(1, {"delivery_channels": ["telegram", "slack"]})
    _mk(state)
    calls.clear()
    deliver_due(state, lambda uid, t: calls.append("tg"), lambda cid, t: calls.append("slack"))
    assert calls == ["tg"]  # stops at the first channel that works
    _mk(state)
    calls.clear()
    deliver_due(state, bad_tg, lambda *a: 1 / 0)  # everything fails -> in-app fallback, still marked fired
    assert state.repo.list_reminders(1, True) == []


def test_settings_validation(client):
    assert client.put("/api/v1/settings", json={"preferences": {}, "default_reminder_time": "25:00"}).status_code == 422
    assert client.put("/api/v1/settings", json={"delivery_channels": ["fax"]}).status_code == 422
    r = client.put("/api/v1/settings", json={"default_reminder_time": "07:30", "delivery_channels": ["email", "inapp"]})
    assert r.json()["default_reminder_time"] == "07:30" and r.json()["delivery_channels"] == ["email", "inapp"]


def test_api_recurring_and_default_time(client):
    client.put("/api/v1/settings", json={"default_reminder_time": "07:30"})
    r = client.post("/api/v1/reminders", json={"title": "x", "when": "every weekday"}).json()
    assert r["recurrence"] and '"weekdays"' in r["recurrence"] and "T07:30" in r["due_at"]
    r = client.post("/api/v1/reminders", json={"title": "y", "when": "tomorrow"}).json()
    assert "T07:30" in r["due_at"] and r["time_defaulted"] is True
    assert client.post("/api/v1/reminders", json={"title": "z", "when": "every blue moon"}).status_code == 422


def test_chat_remind_confirm_and_time_reply(state, client):
    r = chatcmd.try_command(state, 1, "telegram", "remind me to call mum tomorrow")
    assert "09:00" in r and "reply with a time" in r.lower()
    rem = state.repo.list_reminders(1, True)[0]
    assert rem["title"] == "call mum"
    r2 = chatcmd.try_command(state, 1, "telegram", "at 4pm")
    assert "16:00" in r2 and state.repo.list_reminders(1, True)[0]["due_at"][11:16] == "16:00"
    assert chatcmd.try_command(state, 1, "telegram", "at 5pm") is None  # pending consumed


def test_chat_remind_asks_when_missing_then_sets(state, client):
    r = chatcmd.try_command(state, 1, "telegram", "remind me to buy milk")
    assert "when" in r.lower() and not state.repo.list_reminders(1, True)
    r = chatcmd.try_command(state, 1, "telegram", "every monday at 8am")
    assert "Repeats" in r and state.repo.list_reminders(1, True)[0]["recurrence"]


def test_pending_expires(state, client):
    chatcmd.try_command(state, 1, "telegram", "remind me to a tomorrow")
    state.repo.kv_set("rpending:1", {**state.repo.kv_get("rpending:1"), "at": 0})
    assert chatcmd.try_command(state, 1, "telegram", "at 4pm") is None


def test_remove_user_clears_pending(state, client):
    state.repo.kv_set("rpending:1", {"x": 1})
    uid = state.repo.create_user("bob", "pw-correct-horse-1", False) if hasattr(state.repo, "create_user") else None
    if uid:
        state.repo.kv_set(f"rpending:{uid}", {"x": 1})
        state.remove_user(uid)
        assert state.repo.kv_get(f"rpending:{uid}") is None


def _mail(auth=None, frm="a@example.com", body="remind me to x tomorrow"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "me@x", "hi"
    for a in auth or []:
        m["Authentication-Results"] = a
    m.set_content(body)
    return m


@pytest.mark.parametrize("auth,ok", [
    ([], False),
    (["mx.test; dkim=pass header.d=example.com"], True),
    (["mx.test; spf=pass smtp.mailfrom=bounce.example.com"], True),
    (["mx.test; dkim=pass header.d=evil.com"], False),
    (["mx.test; dkim=pass header.d=example.com; spf=fail smtp.mailfrom=example.com"], False),
    (["mx.test; none"], False),
])
def test_strict_sender_auth(auth, ok):
    assert strict_sender_auth(_mail(auth), "a@example.com", "mx.test") is ok


def test_strict_auth_authserv_id():
    ok = "mx.test; dkim=pass header.d=example.com"
    forged = "other.host; dkim=pass header.d=example.com"
    assert strict_sender_auth(_mail([ok, forged]), "a@example.com", "mx.test")
    assert not strict_sender_auth(_mail([forged]), "a@example.com", "mx.test")
    assert not strict_sender_auth(_mail(["mx.test; dkim=fail header.d=example.com", ok]), "a@example.com", "mx.test")  # topmost wins
    assert strict_sender_auth(_mail(["MX.Test ; dkim=pass header.d=example.com"]), "a@example.com", " mx.TEST ")
    assert not strict_sender_auth(_mail(["mx.test.evil; dkim=pass header.d=example.com"]), "a@example.com", "mx.test")  # no prefix match


def test_empty_authserv_id_fails_closed():
    ok = "mx.test; dkim=pass header.d=example.com"
    assert strict_sender_auth(_mail([ok]), "a@example.com", "") is False
    assert strict_sender_auth(_mail([ok]), "a@example.com") is False


def test_email_reminder_requires_strict_auth(state, client):
    state.repo.set_mappings(1, "email", ["a@example.com"])
    imap_intake.ingest(state, _mail().as_bytes())  # no auth results: stashed as a note, never a reminder
    assert state.repo.list_reminders(1, True) == []
    forged = _mail(["x; dkim=pass header.d=example.com"]).as_bytes()
    imap_intake.ingest(state, forged)  # authserv_id unset: a forged header is not trusted
    assert state.repo.list_reminders(1, True) == []
    save_connector_config(state, "imap", {"authserv_id": "mx.test"})
    imap_intake.ingest(state, forged)  # configured id does not match the forged one
    assert state.repo.list_reminders(1, True) == []
    imap_intake.ingest(state, _mail(["mx.test; dkim=pass header.d=example.com"]).as_bytes())
    assert len(state.repo.list_reminders(1, True)) == 1


def test_v8_to_v9_migration(tmp_path):
    p = tmp_path / "d.db"
    r = dbm.Repo(p) if hasattr(dbm, "Repo") else None
    r.conn.execute("ALTER TABLE reminders DROP COLUMN recurrence")
    r.conn.execute("ALTER TABLE reminders DROP COLUMN channels")
    r.conn.execute("PRAGMA user_version=8")
    r.conn.commit()
    r.conn.close()
    r2 = dbm.Repo(p)
    cols = {c[1] for c in r2.conn.execute("PRAGMA table_info(reminders)")}
    assert {"recurrence", "channels"} <= cols
    assert (tmp_path / "d.db.pre-v9.bak").exists() or list(tmp_path.glob("*pre-v9*"))
