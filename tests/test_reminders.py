from datetime import UTC, datetime

import pytest

from backend.reminders import deliver_due, parse_when

NOW = datetime(2026, 12, 29, 15, 30, tzinfo=UTC)  # Tuesday


@pytest.mark.parametrize("text,expected", [
    ("in 30 minutes", "2026-12-29T16:00"),
    ("in 2 hours", "2026-12-29T17:30"),
    ("in an hour", "2026-12-29T16:30"),
    ("in 3 days", "2027-01-01T15:30"),
    ("later today", "2026-12-29T18:30"),
    ("tonight", "2026-12-29T20:00"),
    ("tomorrow", "2026-12-30T09:00"),
    ("tomorrow morning", "2026-12-30T08:00"),
    ("tomorrow at 3pm", "2026-12-30T15:00"),
    ("tomorrow at 7:45 am", "2026-12-30T07:45"),
    ("next week", "2027-01-04T09:00"),
    ("this weekend", "2027-01-02T10:00"),
    ("next monday at 10am", "2027-01-04T10:00"),
    ("friday", "2027-01-01T09:00"),
    ("at 5pm", "2026-12-29T17:00"),
    ("at 9am", "2026-12-30T09:00"),  # already past today -> tomorrow
    ("2027-02-03 14:00", "2027-02-03T14:00"),
])
def test_parse_when(text, expected):
    assert parse_when(text, NOW).strftime("%Y-%m-%dT%H:%M") == expected


def test_parse_when_timezone_and_garbage():
    assert parse_when("tomorrow at 3pm", NOW, "America/New_York").strftime("%H:%M") == "20:00"  # UTC
    assert parse_when("whenever", NOW) is None


def test_reminder_lifecycle(client, cap):
    it = cap("call the bank")
    r = client.post("/api/v1/reminders", json={"item_id": it["id"], "when": "tomorrow at 3pm"})
    assert r.status_code == 201 and r.json()["title"] == "call the bank" and r.json()["status"] == "pending"
    rid = r.json()["id"]
    r2 = client.post("/api/v1/reminders", json={"title": "explicit", "due_at": "2030-01-01T10:00:00Z"}).json()
    ups = client.get("/api/v1/reminders").json()["reminders"]
    assert [x["id"] for x in ups] == [rid, r2["id"]]  # sorted by due date
    assert client.get("/api/v1/reminders?when=past").json()["reminders"] == []
    assert client.post(f"/api/v1/reminders/{rid}/complete").json()["status"] == "done"
    assert client.post(f"/api/v1/reminders/{r2['id']}/dismiss").json()["status"] == "dismissed"
    assert client.get("/api/v1/reminders").json()["reminders"] == []
    assert len(client.get("/api/v1/reminders?when=past").json()["reminders"]) == 2
    up = client.patch(f"/api/v1/reminders/{rid}", json={"when": "in 2 hours", "title": "renamed"}).json()
    assert up["status"] == "pending" and up["title"] == "renamed"
    assert client.delete(f"/api/v1/reminders/{rid}").status_code == 200
    assert client.delete(f"/api/v1/reminders/{rid}").status_code == 404


def test_reminder_validation(client):
    assert client.post("/api/v1/reminders", json={"title": "x", "when": "gibberish"}).status_code == 422
    assert client.post("/api/v1/reminders", json={"title": "x"}).status_code == 422
    assert client.post("/api/v1/reminders", json={"when": "tomorrow"}).status_code == 422
    assert client.post("/api/v1/reminders", json={"item_id": 99, "when": "tomorrow"}).status_code == 404
    assert client.get("/api/v1/reminders?when=nope").status_code == 422


def test_scheduler_fires_due_and_delivers_telegram(client, state):
    from backend.service import save_connector_config
    save_connector_config(state, "telegram", {"enabled": True, "bot_token": "t"})
    state.repo.set_mappings(1, "telegram", ["42"])
    state.repo.create_reminder(1, "due now", "2020-01-01T00:00:00+00:00")
    state.repo.create_reminder(1, "later", "2999-01-01T00:00:00+00:00")
    sent = []
    assert deliver_due(state, lambda uid, text: sent.append((uid, text))) == 1
    assert sent == [(42, "⏰ Reminder: due now")]
    assert deliver_due(state, lambda *a: sent.append(a)) == 0  # not re-sent
    assert [r["title"] for r in client.get("/api/v1/reminders?when=past").json()["reminders"]] == ["due now"]
    assert [r["title"] for r in client.get("/api/v1/reminders").json()["reminders"]] == ["later"]


def test_parse_when_overflow_and_bad_tz():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert parse_when("in 999999999999 days", now=now) is None
    assert parse_when("tomorrow", now=now, tz="Not/AZone") is not None


def test_date_range_bad_tz():
    from backend.search import date_range
    assert date_range("today", tz="Not/AZone") is not None
