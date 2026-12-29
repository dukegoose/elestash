from datetime import UTC, datetime

import pytest

from backend import search

from .conftest import MODEL_CACHE


def test_fts_keyword_search(client, cap):
    a = cap("Quarterly invoice from the plumber")
    cap("Banana bread recipe")
    ids = [i["id"] for i in client.get("/api/v1/items?q=invoice").json()["items"]]
    assert ids == [a["id"]]
    assert [i["id"] for i in client.get("/api/v1/items?q=plumb").json()["items"]] == [a["id"]]  # prefix
    assert client.get("/api/v1/items?q=%22%28%29%3A%3A%2A").status_code == 200  # FTS syntax chars are safe


def test_search_covers_extracted_content_tags_and_checklists(client, cap):
    f = client.post("/api/v1/capture?sync=true", files={"file": ("notes.txt", b"zyxwvu secret manual", "text/plain")}).json()
    t = cap("x #projectfoo")
    c = cap("- buy gizmoblast\n- other")
    for q, want in [("zyxwvu", f), ("projectfoo", t), ("gizmoblast", c)]:
        assert want["id"] in [i["id"] for i in client.get(f"/api/v1/items?q={q}").json()["items"]]


def test_search_respects_filters_and_trash(client, cap):
    a = cap("alpha thing #keep")
    b = cap("alpha other")
    client.delete(f"/api/v1/items/{b['id']}")
    assert [i["id"] for i in client.get("/api/v1/items?q=alpha").json()["items"]] == [a["id"]]
    assert [i["id"] for i in client.get("/api/v1/items?q=alpha&tag=keep").json()["items"]] == [a["id"]]


FIXED = datetime(2026, 12, 29, 15, 30, tzinfo=UTC)  # a Tuesday


@pytest.mark.parametrize("phrase,start,end", [
    ("today", "2026-12-29T00:00:00+00:00", "2026-12-30T00:00:00+00:00"),
    ("yesterday", "2026-12-28T00:00:00+00:00", "2026-12-29T00:00:00+00:00"),
    ("this week", "2026-12-28T00:00:00+00:00", "2027-01-04T00:00:00+00:00"),
    ("last 7 days", "2026-12-22T15:30:00+00:00", "2026-12-29T15:30:01+00:00"),
    ("this month", "2026-12-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00"),
    ("last 30 days", "2026-11-29T15:30:00+00:00", "2026-12-29T15:30:01+00:00"),
])
def test_date_phrases(phrase, start, end):
    assert search.date_range(phrase, FIXED) == (start, end)
    assert search.date_range(phrase.upper(), FIXED) == (start, end)


def test_date_phrase_timezone_and_unknown():
    s, e = search.date_range("today", FIXED, "America/Los_Angeles")
    assert s == "2026-12-29T08:00:00+00:00"
    assert search.date_range("next century", FIXED) is None
    assert search.extract_date_phrase("invoices last 7 days") == ("invoices", "last 7 days")
    assert search.extract_date_phrase("no phrase here") == ("no phrase here", None)


def test_list_filtered_by_date_phrase(client, cap, state):
    old = cap("old thing")
    cap("new thing")
    state.repo.x("UPDATE items SET created_at='2020-01-01T00:00:00+00:00' WHERE id=?", old["id"])
    assert [i["body"] for i in client.get("/api/v1/items?date=today").json()["items"]] == ["new thing"]
    assert [i["body"] for i in client.get("/api/v1/items?q=thing today").json()["items"]] == ["new thing"]
    assert len(client.get("/api/v1/items?date=last 30 days").json()["items"]) == 1
    assert client.get("/api/v1/items?date=someday").status_code == 422


@pytest.mark.slow
def test_semantic_search_zero_keyword_overlap(tmp_path):
    """Real ONNX model (downloaded once into .pytest_cache). Query shares NO words with the target item."""
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from backend.search import Embedder
    from .conftest import FakeTranscriber, PW, make_settings
    s = make_settings(tmp_path)
    app = create_app(s, embedder=Embedder(s.embed_model, MODEL_CACHE), transcriber=FakeTranscriber())
    c = TestClient(app)
    c.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
    post = lambda t: c.post("/api/v1/capture?sync=true", json={"text": t}).json()
    passport = post("Renew my passport before the trip to Japan next spring")
    post("Banana bread recipe: three ripe bananas, walnuts and brown sugar")
    post("Dentist appointment moved to Thursday afternoon")
    q = "travel paperwork lapsing soon"
    assert not set(q.split()) & set(passport["body"].lower().split())
    res = c.get("/api/v1/items", params={"q": q}).json()["items"]
    assert res and res[0]["id"] == passport["id"]
    assert c.get("/health").json()["models"]["embedding"]["loaded"] is True
