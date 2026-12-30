from datetime import UTC, datetime, timedelta

import pytest

from backend.db import Repo, expiry_utc, now_iso
from backend.reminders import deliver_due

from .test_multiuser import add_user


def iso(**kw):
    return (datetime.now(UTC) + timedelta(**kw)).isoformat(timespec="seconds")


def make(client, text="note", **kw):
    r = client.post("/api/v1/capture?sync=true", json={"text": text, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def set_tz(client, tz):
    assert client.put("/api/v1/settings", json={"timezone": tz}).status_code == 200


def force_due(state, iid, when=None):
    state.repo.x("UPDATE items SET expires_at=? WHERE id=?", when or now_iso(), iid)


def row(state, iid):
    return state.repo.q1("SELECT deleted_at, expires_at FROM items WHERE id=?", iid)


# ---- API ----
def test_capture_json_multipart_file_and_none(client):
    when = iso(days=3)
    assert make(client)["expires_at"] is None
    assert make(client, expires_at=when)["expires_at"] == when[:19] + "+00:00"
    r = client.post("/api/v1/capture?sync=true", data={"text": "m", "expires_at": "2099-01-01"})
    assert r.status_code == 201 and r.json()["expires_at"] == "2099-01-02T00:00:00+00:00"
    r = client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"hi", "text/plain")}, data={"expires_at": when})
    assert r.status_code == 201 and r.json()["expires_at"] and r.json()["kind"] != "note"
    r = client.post("/api/v1/capture?sync=true", files={"file": ("b.txt", b"hi", "text/plain")})
    assert r.json()["expires_at"] is None
    assert client.get(f"/api/v1/items/{r.json()['id']}").json()["expires_at"] is None


def test_patch_set_change_clear_and_preserve(client):
    it = make(client)
    a, b = iso(days=2), iso(days=5)
    assert client.patch(f"/api/v1/items/{it['id']}", json={"expires_at": a}).json()["expires_at"][:19] == a[:19]
    r = client.patch(f"/api/v1/items/{it['id']}", json={"pinned": True})  # unrelated edit keeps it
    assert r.json()["expires_at"][:19] == a[:19]
    assert client.patch(f"/api/v1/items/{it['id']}", json={"expires_at": b}).json()["expires_at"][:19] == b[:19]
    assert client.patch(f"/api/v1/items/{it['id']}", json={"expires_at": None}).json()["expires_at"] is None
    assert client.patch(f"/api/v1/items/{it['id']}", json={"title": None}).status_code == 422


def test_unrelated_edit_does_not_revalidate_past_expiry(client, state):
    it = make(client, expires_at=iso(days=1))
    force_due(state, it["id"], iso(seconds=-5))
    state.repo.x("UPDATE items SET deleted_at=NULL WHERE id=?", it["id"])
    assert client.patch(f"/api/v1/items/{it['id']}", json={"title": "x"}).status_code == 200


@pytest.mark.parametrize("bad", ["nope", "2030-13-40", "2030-01-01T10:00:00", "2001-01-01", iso(seconds=-60), iso(seconds=-1), "", 5])
def test_invalid_naive_past_rejected(client, bad):
    assert client.post("/api/v1/capture?sync=true", json={"text": "x", "expires_at": bad}).status_code == 422
    it = make(client)
    assert client.patch(f"/api/v1/items/{it['id']}", json={"expires_at": bad}).status_code == 422
    assert client.get(f"/api/v1/items/{it['id']}").json()["expires_at"] is None


def test_other_users_cannot_change_expiry(client, app):
    it = make(client, expires_at=iso(days=2))
    bob, _ = add_user(client, app)
    assert bob.patch(f"/api/v1/items/{it['id']}", json={"expires_at": None}).status_code == 404
    assert client.get(f"/api/v1/items/{it['id']}").json()["expires_at"]


# ---- timezone ----
def test_date_ends_at_local_midnight_with_dst():
    ny = "America/New_York"
    assert expiry_utc("2030-06-15", ny) == "2030-06-16T04:00:00+00:00"
    assert expiry_utc("2030-01-15", ny) == "2030-01-16T05:00:00+00:00"
    assert expiry_utc("2030-03-09", ny) == "2030-03-10T05:00:00+00:00"  # day before spring forward
    assert expiry_utc("2030-03-10", ny) == "2030-03-11T04:00:00+00:00"  # the 23-hour day
    assert expiry_utc("2030-11-02", ny) == "2030-11-03T04:00:00+00:00"
    assert expiry_utc("2030-11-03", ny) == "2030-11-04T05:00:00+00:00"  # the 25-hour day
    assert expiry_utc("2030-02-28", ny) == "2030-03-01T05:00:00+00:00"  # month end
    assert expiry_utc("2030-12-31", ny) == "2031-01-01T05:00:00+00:00"


def test_utc_fallback_and_offset_timestamps():
    assert expiry_utc("2030-06-15") == "2030-06-16T00:00:00+00:00"
    assert expiry_utc("2030-06-15", "Not/AZone") == "2030-06-16T00:00:00+00:00"
    assert expiry_utc("2030-06-15T12:00:00-04:00", "Asia/Tokyo") == "2030-06-15T16:00:00+00:00"
    assert expiry_utc("2030-06-15T12:00:00Z") == "2030-06-15T12:00:00+00:00"


def test_saved_timezone_used_and_later_change_does_not_move_it(client):
    set_tz(client, "America/New_York")
    it = make(client, expires_at="2030-06-15")
    assert it["expires_at"] == "2030-06-16T04:00:00+00:00"
    set_tz(client, "Asia/Tokyo")
    assert client.get(f"/api/v1/items/{it['id']}").json()["expires_at"] == "2030-06-16T04:00:00+00:00"
    assert client.patch(f"/api/v1/items/{it['id']}", json={"expires_at": "2030-06-15"}).json()["expires_at"] == "2030-06-15T15:00:00+00:00"


def test_today_expires_at_end_of_today(client):
    today = datetime.now(UTC).date().isoformat()
    assert make(client, expires_at=today)["expires_at"][:10] == (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


# ---- scheduler ----
def test_expire_moves_to_trash_once_and_only_due(client, state):
    due, later, never = make(client, "due"), make(client, "later", expires_at=iso(days=2)), make(client, "never")
    force_due(state, due["id"])  # exactly at "now" counts as due
    assert state.expire_items() == 1
    r = row(state, due["id"])
    assert r["deleted_at"] and r["expires_at"] is None
    assert state.expire_items() == 0 and row(state, due["id"])["deleted_at"] == r["deleted_at"]
    assert row(state, later["id"])["deleted_at"] is None and row(state, later["id"])["expires_at"]
    assert row(state, never["id"])["deleted_at"] is None
    ids = [i["id"] for i in client.get("/api/v1/items").json()["items"]]
    assert due["id"] not in ids and later["id"] in ids
    assert due["id"] in [i["id"] for i in client.get("/api/v1/items?trash=true").json()["items"]]


def test_expired_item_starts_trash_retention_and_keeps_attachment(client, state):
    f = client.post("/api/v1/capture?sync=true", files={"file": ("a.txt", b"keepme", "text/plain")}, data={"expires_at": iso(days=1)}).json()
    force_due(state, f["id"], iso(days=-40))  # overdue for a long time (server was down)
    state.expire_items()
    assert state.repo.expired_trash() == []  # retention starts at expiry, not at the old date
    assert state.purge_trash() is None and row(state, f["id"])
    assert client.post(f"/api/v1/items/{f['id']}/restore").status_code == 200
    assert client.get(f"/api/v1/items/{f['id']}").json()["expires_at"] is None
    asset = client.get(f"/api/v1/items/{f['id']}").json()["assets"][0]
    assert client.get(f"/api/v1/media/{asset['id']}").content == b"keepme"
    # after 30+ days in trash the usual purge deletes it
    state.repo.x("UPDATE items SET deleted_at=? WHERE id=?", iso(days=-31), f["id"])
    state.purge_trash()
    assert row(state, f["id"]) is None


def test_expiry_across_users_archived_and_pinned(client, app, state):
    bob, _ = add_user(client, app)
    a = make(client, "a", expires_at=iso(days=1))
    client.patch(f"/api/v1/items/{a['id']}", json={"archived": True, "pinned": True})
    b = bob.post("/api/v1/capture?sync=true", json={"text": "b", "expires_at": iso(days=1)}).json()
    force_due(state, a["id"])
    force_due(state, b["id"])
    assert state.expire_items() == 2
    assert row(state, a["id"])["deleted_at"] and row(state, b["id"])["deleted_at"]


def test_reminder_does_not_fire_for_expired_item(client, state):
    it = make(client, "remind me", expires_at=iso(days=1))
    client.post("/api/v1/reminders", json={"item_id": it["id"], "due_at": iso(seconds=3600)})
    state.repo.x("UPDATE reminders SET due_at=?", iso(seconds=-5))
    force_due(state, it["id"])
    state.expire_items()
    assert deliver_due(state) == 0
    assert state.repo.q1("SELECT status FROM reminders")["status"] == "pending"


def test_search_excludes_expired(client, state):
    it = make(client, "zebrafish quokka", expires_at=iso(days=1))
    assert client.get("/api/v1/items?q=quokka").json()["items"]
    force_due(state, it["id"])
    state.expire_items()
    assert client.get("/api/v1/items?q=quokka").json()["items"] == []


# ---- restore ----
def test_restore_expired_and_manually_trashed(client, state):
    keep, past = make(client, "k", expires_at=iso(days=5)), make(client, "p", expires_at=iso(days=1))
    for i in (keep, past):
        client.delete(f"/api/v1/items/{i['id']}")
    assert row(state, keep["id"])["expires_at"]  # manual trash keeps a future date
    force_due(state, past["id"], iso(seconds=-5))  # passes while in Trash
    assert state.expire_items() == 0  # trashed items are not touched
    r = client.post(f"/api/v1/items/{keep['id']}/restore").json()
    assert r["expires_at"]
    assert client.post(f"/api/v1/items/{past['id']}/restore").json()["expires_at"] is None
    assert state.expire_items() == 0 and row(state, past["id"])["deleted_at"] is None


def test_bulk_undo_clears_passed_expiry(client, state):
    it = make(client, "b", expires_at=iso(days=1))
    r = client.post("/api/v1/items/bulk", json={"ids": [it["id"]], "action": "trash"})
    assert r.status_code == 200, r.text
    force_due(state, it["id"], iso(seconds=-5))
    undo = r.json()["undo"]
    assert client.post("/api/v1/items/bulk/undo", json={"undo": undo}).status_code == 200
    assert dict(row(state, it["id"])) == {"deleted_at": None, "expires_at": None}


def test_bulk_undo_of_archive_keeps_passed_expiry(client, state):
    it = make(client, "a", expires_at=iso(days=1))
    r = client.post("/api/v1/items/bulk", json={"ids": [it["id"]], "action": "archive"})
    assert r.status_code == 200, r.text
    force_due(state, it["id"], iso(seconds=-5))
    assert client.post("/api/v1/items/bulk/undo", json={"undo": r.json()["undo"]}).status_code == 200
    assert row(state, it["id"])["expires_at"] is not None  # not restored from Trash, so the date stays for the scheduler
    assert state.expire_items() == 1


# ---- migration ----
def test_migrates_populated_v11_and_fresh_v12(tmp_path):
    p = tmp_path / "v11.db"
    r = Repo(p)
    assert r.conn.execute("PRAGMA user_version").fetchone()[0] == 14
    assert r.conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_items_expires_at'").fetchone()
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep", expires_at=iso(days=3))
    r.conn.execute("DROP INDEX idx_items_expires_at")
    r.conn.execute("ALTER TABLE items DROP COLUMN expires_at")
    r.conn.execute("PRAGMA user_version=11")
    r.conn.commit()
    r.close()
    r = Repo(p)  # upgrade backs up first, adds the column and index
    assert list(tmp_path.glob("v11.db.pre-v12-*.bak"))
    assert r.get_item(uid, iid)["title"] == "keep" and r.get_item(uid, iid)["expires_at"] is None
    assert r.conn.execute("SELECT 1 FROM sqlite_master WHERE name='idx_items_expires_at'").fetchone()
    r.close()
    r = Repo(p)  # re-run is a no-op
    assert r.conn.execute("PRAGMA user_version").fetchone()[0] == 14
    assert len(list(tmp_path.glob("v11.db.pre-v12-*.bak"))) == 1
