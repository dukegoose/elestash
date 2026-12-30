"""Code Review #2, batch 2: embedding cache, hashing, safe_fetch ordering/deadline, query caps, digest ordering."""
import io
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from backend import reminders, security
from backend.db import Repo
from backend.reminders import send_digests, to_iso
from backend.routes.items import _fingerprint
from backend.search import fts_match, hybrid_search


def repo(tmp_path, users=1):
    r = Repo(tmp_path / "t.db")
    for n in range(users):
        r.create_user(f"u{n}", "x", n == 0)
    return r


def test_embedding_incremental_update_and_lru(tmp_path):
    r = repo(tmp_path, 20)
    a, b = r.create_item(1, title="a"), r.create_item(1, title="b")
    r.set_embedding(a, np.array([1, 0], dtype=np.float32))
    r.embedding_matrix(1, {})
    cached = r._emb_cache[1]
    r.set_embedding(b, np.array([0, 1], dtype=np.float32))  # appended in place, no reload
    assert r._emb_cache[1] is not cached and r._emb_cache[1][0] == [a, b]
    r.set_embedding(a, np.array([0, 1], dtype=np.float32))  # replaced in place
    assert r._emb_cache[1][1][0].tolist() == [0, 1] and r._emb_cache[1][0] == [a, b]
    r.set_embedding(b, np.array([1, 0, 0], dtype=np.float32))  # dimension change drops the entry
    assert 1 not in r._emb_cache
    for uid in range(1, 21):
        r.set_embedding(r.create_item(uid, title="x"), np.ones(2, dtype=np.float32))
        r.embedding_matrix(uid, {})
    assert len(r._emb_cache) == 16 and 1 not in r._emb_cache and 20 in r._emb_cache


def test_mixed_dimensions_do_not_crash_search(tmp_path):
    r = repo(tmp_path)
    old, new = r.create_item(1, title="old"), r.create_item(1, title="new")
    r.reindex(old)
    r.set_embedding(old, np.array([1, 0], dtype=np.float32))
    r.set_embedding(new, np.array([1, 0, 0], dtype=np.float32))
    assert r.embedding_matrix(1, {})[0] == [new]  # newest dimension wins
    assert r.embedding_matrix(1, {}, 2)[0] == [old]
    emb = SimpleNamespace(embed_query=lambda q: np.array([1, 0], dtype=np.float32))
    assert old in hybrid_search(r, emb, 1, "zzz", {})  # query dim 2 -> uses the dim-2 vectors
    boom = SimpleNamespace(embed_query=lambda q: (_ for _ in ()).throw(RuntimeError()))
    assert hybrid_search(r, boom, 1, "old", {}) == [old]  # keyword-only fallback


def test_streaming_fingerprint_is_chunk_stable():
    big = b"x" * (3 * 1024 * 1024 + 7)
    f = lambda: _fingerprint({"a": 1, "files": [("n", "t", io.BytesIO(big))]})
    assert f() == f() != _fingerprint({"a": 1, "files": [("n", "t", io.BytesIO(big + b"y"))]})


def test_query_token_cap():
    assert fts_match(" ".join(f"w{i}" for i in range(100))).count("*") == 16


def test_resolve_host_ipv4_first(monkeypatch):
    ai = lambda ip: (0, 0, 0, "", (ip, 80))
    monkeypatch.setattr(security.socket, "getaddrinfo", lambda *a, **k: [ai("2606:4700::1"), ai("1.1.1.1"), ai("2606:4700::2"), ai("1.1.1.1"), ai("8.8.8.8")])
    assert security.resolve_host("h", 80) == ["1.1.1.1", "8.8.8.8", "2606:4700::1", "2606:4700::2"]


def test_safe_fetch_falls_back_to_next_ip(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["1.1.1.1", "8.8.8.8"])
    seen = []

    def handler(req):
        seen.append(req.url.host)
        if req.url.host == "1.1.1.1":
            raise httpx.ConnectError("down", request=req)
        return httpx.Response(200, text="ok")
    r = security.safe_fetch("http://example.com/", transport=httpx.MockTransport(handler))
    assert r.text == "ok" and seen == ["1.1.1.1", "8.8.8.8"]
    with pytest.raises(httpx.ConnectError):
        security.safe_fetch("http://example.com/", transport=httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("x", request=req))))


def test_safe_fetch_total_deadline(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["1.1.1.1"])
    t = iter(range(0, 1000, 20))
    monkeypatch.setattr(security.time, "monotonic", lambda: next(t))  # each call jumps 20 s
    body = httpx.ByteStream(b"x" * 200_000)
    with pytest.raises(httpx.ReadTimeout):
        security.safe_fetch("http://example.com/", timeout=5, transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=body)))


def test_digest_not_marked_when_all_channels_fail(state, client, monkeypatch):
    now = datetime.now(UTC)
    state.repo.create_item(1, title="saved yesterday", kind="note", source="api", status="ready")
    state.repo.x("UPDATE items SET created_at=?", to_iso(now - timedelta(days=1)))
    state.repo.set_prefs(1, {"digest_enabled": True, "digest_hour": now.hour, "digest_channel": "chat", "timezone": "UTC"})
    monkeypatch.setattr(reminders, "_send_channel", lambda *a, **k: False)
    assert send_digests(state, None, None, now) == 0
    assert state.repo.q1("SELECT 1 x FROM kv WHERE key='digest:1'") is None
    monkeypatch.setattr(reminders, "_send_channel", lambda *a, **k: True)
    assert send_digests(state, None, None, now) == 1  # retried on the next tick
    assert send_digests(state, None, None, now) == 0
