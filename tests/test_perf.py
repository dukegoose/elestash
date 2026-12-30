"""Batch 2 performance/robustness regressions."""
import asyncio
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np

from backend import media, worker
from backend.db import Repo, now_iso
from backend.search import Embedder

INDEXES = {"idx_assets_item", "idx_checklist_item", "idx_item_tags_tag", "idx_items_feed", "idx_items_deleted",
           "idx_items_status", "idx_reminders_due", "idx_sessions_user", "idx_sessions_expires", "idx_api_tokens_user",
           "idx_connector_maps_user"}


def repo(tmp_path):
    r = Repo(tmp_path / "t.db")
    r.create_user("a", "x", True)
    r.create_user("b", "x")
    return r


def test_v4_indexes_and_upgrade_from_v3(tmp_path):
    r = repo(tmp_path)
    assert r.q1("PRAGMA user_version")["user_version"] == 12
    assert INDEXES <= {x["name"] for x in r.q("SELECT name FROM sqlite_master WHERE type='index'")}
    iid = r.create_item(1, title="keep me")
    for n in INDEXES:
        r.conn.execute(f"DROP INDEX {n}")
    r.conn.execute("PRAGMA user_version=3")
    r.close()
    r2 = Repo(tmp_path / "t.db")
    assert INDEXES <= {x["name"] for x in r2.q("SELECT name FROM sqlite_master WHERE type='index'")}
    assert r2.get_item(1, iid)["title"] == "keep me"


def test_purge_expired_auth(tmp_path):
    r = repo(tmp_path)
    past, fut = (datetime.now(UTC) - timedelta(hours=1)).isoformat(), (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    r.create_session("old", 1, past)
    r.create_session("new", 1, fut)
    r.set_pairing_code(1, "c1", past)
    r.set_pairing_code(2, "c2", fut)
    assert r.purge_expired_auth() == 2
    assert [x["token_hash"] for x in r.q("SELECT token_hash FROM sessions")] == ["new"]
    assert [x["user_id"] for x in r.q("SELECT user_id FROM pairing_codes")] == [2]


def test_extract_text_file_bounded(tmp_path):
    p = tmp_path / "big.txt"
    p.write_text("é" * (media.MAX_TEXT_CHARS + 50), encoding="utf-8")
    assert len(media.extract_text_file(p)) == media.MAX_TEXT_CHARS


def test_embedder_zero_vector_no_nan():
    e = Embedder("m", "/tmp")
    e._m = SimpleNamespace(passage_embed=lambda t: [[0.0, 0.0]], query_embed=lambda t: [[0.0, 0.0]])
    assert not np.isnan(e.embed(["x"])).any() and not np.isnan(e.embed_query("x")).any()


def test_embedding_cache_invalidation(tmp_path):
    r = repo(tmp_path)
    a, b = r.create_item(1, title="a"), r.create_item(1, title="b")
    r.set_embedding(a, np.array([1, 0], dtype=np.float32))
    assert r.embedding_matrix(1, {})[0] == [a] and 1 in r._emb_cache
    r.set_embedding(b, np.array([0, 1], dtype=np.float32))
    assert r.embedding_matrix(1, {})[0] == [a, b]
    r.soft_delete(1, a)  # filter comes from SQLite, so no stale hit
    assert r.embedding_matrix(1, {})[0] == [b]
    assert [i for i, _ in r.embedding_rows(1, {"trash": True})] == [a]
    r.hard_delete(1, [b])
    assert 1 not in r._emb_cache and r.embedding_matrix(1, {})[0] == []
    c = r.create_item(2, title="c")
    r.set_embedding(c, np.array([1, 0], dtype=np.float32))
    r.embedding_matrix(2, {})
    r.remove_user(2)
    assert 2 not in r._emb_cache


def test_list_items_trims_content_and_hides_embedding(tmp_path):
    r = repo(tmp_path)
    iid = r.create_item(1, title="t")
    r.update_item(1, iid, content="z" * 1000)
    r.set_embedding(iid, np.ones(2, dtype=np.float32))
    assert len(r.list_items(1, {})[0]["content"]) == 300 and len(r.items_by_ids(1, [iid])[0]["content"]) == 300
    assert len(r.items_by_ids(1, [iid], full=True)[0]["content"]) == 1000
    assert "embedding" not in r.get_item(1, iid)


def test_api_token_last_used_throttled(tmp_path):
    r = repo(tmp_path)
    r.create_api_token(1, "t", "h", ["read"])
    assert r.api_token_by_hash("h")["last_used_at"] is None
    first = r.q1("SELECT last_used_at FROM api_tokens")["last_used_at"]
    assert first
    r.api_token_by_hash("h")
    assert r.q1("SELECT last_used_at FROM api_tokens")["last_used_at"] == first
    old = (datetime.now(UTC) - timedelta(minutes=5)).isoformat(timespec="seconds")
    r.x("UPDATE api_tokens SET last_used_at=?", old)
    r.api_token_by_hash("h")
    assert r.q1("SELECT last_used_at FROM api_tokens")["last_used_at"] > old


def test_tag_rename_delete_reindex(tmp_path):
    r = repo(tmp_path)
    iid = r.create_item(1, title="x")
    r.add_manual_tags(1, iid, ["old"])
    tid = r.list_tags(1)[0]["id"]
    r.update_tag(1, tid, name="fresh")
    assert r.fts_ids(1, '"fresh"*', {}) == [iid]
    assert r.delete_tag(1, tid) and r.fts_ids(1, '"fresh"*', {}) == []


def test_transcribe_uses_temp_wav(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        open(cmd[-1], "wb").write(b"R" * 100)
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0)

    t = media.Transcriber("m", tmp_path)
    t._m = SimpleNamespace(transcribe=lambda p, vad_filter: (seen.setdefault("wav", p) and [SimpleNamespace(text=" hi ")], None))
    monkeypatch.setattr(media.subprocess, "run", fake_run)
    assert t.transcribe("in.mp3") == "hi" and seen["wav"].endswith(".wav") and "-t" in seen["cmd"]
    monkeypatch.setattr(media.subprocess, "run", lambda cmd, **kw: open(cmd[-1], "wb").write(b"") and None)
    assert t.transcribe("in.mp3") == ""


def test_worker_dedupe_lanes_and_deleted_item(tmp_path):
    r = repo(tmp_path)
    note, voice = r.create_item(1, title="n"), r.create_item(1, title="v")
    r.add_asset(1, voice, "a1", "a1.mp3", "v.mp3", "audio/mpeg", 1, "voice")
    vid = r.create_item(1, title="y", url="https://youtu.be/x")
    state = SimpleNamespace(repo=r)

    async def go():
        w = worker.Worker(state)
        w.loop, w.fast, w.slow = asyncio.get_running_loop(), asyncio.Queue(), asyncio.Queue()
        for args in [(note, False), (note, False), (note, True), (voice, False), (vid, False)]:
            await w._enqueue(*args)
        await w._enqueue(note, True)  # covered by the queued full pass
        return w.fast.qsize(), w.slow.qsize()

    assert asyncio.run(go()) == (1, 2)
    assert worker.process_item(SimpleNamespace(repo=r), 99999) == "error"  # missing item
