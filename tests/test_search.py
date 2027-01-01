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
    from .conftest import FakeTranscriber, PW, make_settings, setup_admin
    s = make_settings(tmp_path)
    app = create_app(s, embedder=Embedder(s.embed_model, MODEL_CACHE), transcriber=FakeTranscriber())
    c = TestClient(app)
    setup_admin(c, "a")
    post = lambda t: c.post("/api/v1/capture?sync=true", json={"text": t}).json()
    passport = post("Renew my passport before the trip to Japan next spring")
    post("Banana bread recipe: three ripe bananas, walnuts and brown sugar")
    post("Dentist appointment moved to Thursday afternoon")
    q = "travel paperwork lapsing soon"
    assert not set(q.split()) & set(passport["body"].lower().split())
    res = c.get("/api/v1/items", params={"q": q}).json()["items"]
    assert res and res[0]["id"] == passport["id"]
    assert c.get("/health").json()["models"]["embedding"]["loaded"] is True


def _at(state, iid, ts):
    state.repo.x("UPDATE items SET created_at=? WHERE id=?", ts, iid)


def _bodies(c, qs):
    r = c.get("/api/v1/items?" + qs)
    assert r.status_code == 200, r.text
    return sorted(i["body"] for i in r.json()["items"])


@pytest.fixture
def dated(cap, state):
    for body, ts in [("before", "2026-12-09T23:59:59+00:00"), ("first", "2026-12-10T00:00:00+00:00"),
                     ("endday", "2026-12-20T23:59:59+00:00"), ("after", "2026-12-21T00:00:00+00:00")]:
        _at(state, cap(body)["id"], ts)


def test_date_bounds_unit():
    assert search.parse_date_bounds("2026-12-10", "2026-12-20") == ("2026-12-10T00:00:00+00:00", "2026-12-21T00:00:00+00:00")
    assert search.parse_date_bounds(None, None) == (None, None)
    assert search.parse_date_bounds("2026-12-10", None, "Nope/Zone")[0] == "2026-12-10T00:00:00+00:00"
    with pytest.raises(ValueError):
        search.parse_date_bounds("2026-12-5", None)


def test_start_end_range(client, dated):
    assert _bodies(client, "start=2026-12-10&end=2026-12-20") == ["endday", "first"]
    assert _bodies(client, "start=2026-12-10") == ["after", "endday", "first"]
    assert _bodies(client, "end=2026-12-20") == ["before", "endday", "first"]
    assert _bodies(client, "start=2026-12-10&end=2026-12-20&date=today") == ["endday", "first"]  # explicit range wins


def test_range_uses_user_timezone(client, cap, state):
    _at(state, cap("late")["id"], "2026-12-11T03:00:00+00:00")  # Dec 10 22:00 in New York
    assert _bodies(client, "start=2026-12-10&end=2026-12-10") == []
    client.put("/api/v1/settings", json={"timezone": "America/New_York"})
    assert _bodies(client, "start=2026-12-10&end=2026-12-10") == ["late"]
    assert _bodies(client, "start=2026-12-11") == []


@pytest.mark.parametrize("qs", ["start=2026-12-20&end=2026-12-10", "start=2026-13-40", "end=not-a-date", "start=2026-1-1"])
def test_bad_range_422(client, qs):
    assert client.get("/api/v1/items?" + qs).status_code == 422


def test_range_with_keyword_search(client, cap, state):
    _at(state, cap("invoice in range")["id"], "2026-12-15T12:00:00+00:00")
    _at(state, cap("invoice out of range")["id"], "2026-11-01T12:00:00+00:00")
    _at(state, cap("banana in range")["id"], "2026-12-15T12:00:00+00:00")
    assert _bodies(client, "q=invoice&start=2026-12-01&end=2026-12-31") == ["invoice in range"]


def test_range_isolated_between_users(client, app, cap, state):
    from .test_multiuser import add_user
    bob, bob_id = add_user(client, app)
    _at(state, cap("alice secret invoice")["id"], "2026-12-15T12:00:00+00:00")
    bid = bob.post("/api/v1/capture", data={"text": "bob invoice"}).json()["id"]
    _at(state, bid, "2026-12-15T12:00:00+00:00")
    for c, want in ((client, "alice secret invoice"), (bob, "bob invoice")):
        assert _bodies(c, "start=2026-12-01&end=2026-12-31") == [want]
        assert _bodies(c, "q=invoice&start=2026-12-01&end=2026-12-31") == [want]


def test_search_hides_unrelated_notes(client, cap):
    """Regression: a query used to return every note (low semantic cutoff merged unrelated ones in)."""
    a, b = cap("Quarterly invoice from the plumber #finance"), cap("Invoice reminder #finance")
    for t in ("Banana bread recipe #cooking", "Dentist appointment Thursday", "Wifi password on the fridge"):
        cap(t)
    ids = lambda qs: sorted(i["id"] for i in client.get("/api/v1/items?" + qs).json()["items"])
    assert ids("q=invoice") == sorted([a["id"], b["id"]])
    assert ids("q=zzzunmatched") == []  # empty result, not the full list
    assert len(ids("q=")) == 5  # clearing the search restores everything


def test_hashtag_search_is_exact_tag_filter(client, cap):
    a = cap("pay plumber #finance")
    cap("money is a word here but not a tag")
    cap("Banana bread #cooking")
    ids = lambda qs: [i["id"] for i in client.get("/api/v1/items?" + qs).json()["items"]]
    assert ids("q=%23finance") == [a["id"]]
    assert ids("q=%23finance&tag=finance") == [a["id"]]
    assert ids("q=%23finance plumber") == [a["id"]]
    assert ids("q=%23cooking plumber") == []  # typed tag AND word
    assert ids("q=%23nosuchtag") == []
    assert ids("tags=finance") == [a["id"]]  # hashtag filter alone


def test_search_keeps_pinned_and_date_filters(client, cap, state):
    a, b = cap("invoice one"), cap("invoice two")
    client.patch(f"/api/v1/items/{a['id']}", json={"pinned": True})
    state.repo.x("UPDATE items SET created_at='2020-01-01T00:00:00+00:00' WHERE id=?", b["id"])
    assert [i["id"] for i in client.get("/api/v1/items?q=invoice&pinned=true").json()["items"]] == [a["id"]]
    assert [i["id"] for i in client.get("/api/v1/items?q=invoice&date=today").json()["items"]] == [a["id"]]


def test_typed_hashtag_preserves_selected_tag_filter(client, cap):
    a = cap("work note #finance #health")
    b = cap("travel note #finance #travel")
    cap("other note #finance #cooking")
    cap("unrelated entry #health")
    from urllib.parse import urlencode

    ids = lambda **p: sorted(i["id"] for i in client.get("/api/v1/items?" + urlencode(p, doseq=True)).json()["items"])
    assert ids(q="#finance", tags=["health", "travel"], match="any") == sorted([a["id"], b["id"]])
    assert ids(q="#finance", tags=["health", "travel"], match="all") == []
    assert ids(q="#finance #health") == [a["id"]]
