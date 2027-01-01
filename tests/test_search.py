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


# ---------- boolean / phrase search ----------
P = search.parse_boolean


def test_parse_plain_is_none():
    for q in ["invoice", "hay delivery", "and or not", "#finance", "well-known (x)", "a - b", "", "   ", 'unbalanced "quote', '""']:
        assert P(q) is None


def test_parse_operators():
    assert P('"hay delivery"') == ("phrase", "hay delivery")
    assert P("a b AND c") == ("and", [("word", ["a"]), ("word", ["b"]), ("word", ["c"])])
    assert P("a OR b c") == ("or", [("word", ["a"]), ("and", [("word", ["b"]), ("word", ["c"])])])
    assert P("a NOT b") == ("and", [("word", ["a"]), ("not", ("word", ["b"]))])
    assert P("a -b") == P("a NOT b")
    assert P("-#finance") == ("not", ("tag", "finance"))
    assert P("#finance OR #barn") == ("or", [("tag", "finance"), ("tag", "barn")])
    assert P("(a OR b) c") == ("and", [("or", [("word", ["a"]), ("word", ["b"])]), ("word", ["c"])])
    assert P('-"a  b"') == ("not", ("phrase", "a b"))
    assert P("a and b OR c") == ("or", [("and", [("word", ["a"]), ("word", ["and"]), ("word", ["b"])]), ("word", ["c"])])  # lowercase = words


@pytest.mark.parametrize("q", ['""', "AND", "a AND", "OR a", "a OR OR b", "a NOT", "NOT", "-", "((a", "a))", ")(", 'a "b', '"', "a AND OR b", "(" * 500 + "a AND b", '"" a'])
def test_parse_odd_never_raises(q):
    P(q)


def test_parse_dangling_operators_ignored():
    assert P("a AND") == ("word", ["a"])
    assert P("OR a") == ("word", ["a"])
    assert P('"" a OR') == ("word", ["a"])
    assert P("((a OR b") == ("or", [("word", ["a"]), ("word", ["b"])])


def test_date_phrase_in_quotes_kept():
    assert search.extract_date_phrase('"last 7 days" report') == ('"last 7 days" report', None)
    assert search.extract_date_phrase('"hay" invoices today') == ('"hay" invoices', "today")
    assert search.extract_date_phrase("invoices last 7 days") == ("invoices", "last 7 days")


def _ids(client, q, extra=""):
    from urllib.parse import quote
    r = client.get(f"/api/v1/items?q={quote(q)}&{extra}")  # params= would replace the filter query string
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()["items"]]


@pytest.fixture
def corpus(cap):
    d = {
        "hay": cap("Hay delivery on Friday #barn"),
        "hay2": cap("Delivery of hay is late #barn"),
        "inv": cap("Invoice for hay delivery #finance"),
        "inv2": cap("Invoice from plumber #finance"),
        "bread": cap("Banana bread recipe"),
    }
    return d


def test_api_phrase_and_or_not(client, corpus):
    c = corpus
    assert set(_ids(client, '"hay delivery"')) == {c["hay"]["id"], c["inv"]["id"]}
    assert set(_ids(client, '"HAY   DELIVERY"')) == {c["hay"]["id"], c["inv"]["id"]}  # case + whitespace
    assert set(_ids(client, "hay AND delivery")) == {c["hay"]["id"], c["hay2"]["id"], c["inv"]["id"]}
    assert set(_ids(client, "plumber OR banana")) == {c["inv2"]["id"], c["bread"]["id"]}
    assert set(_ids(client, "invoice NOT plumber")) == {c["inv"]["id"]}
    assert set(_ids(client, "invoice -plumber")) == {c["inv"]["id"]}
    assert set(_ids(client, '"hay delivery" -invoice')) == {c["hay"]["id"]}
    assert set(_ids(client, "(plumber OR banana) AND NOT bread")) == {c["inv2"]["id"]}
    assert set(_ids(client, "hay NOT (invoice OR late)")) == {c["hay"]["id"]}


def test_api_not_only_lists_non_matching(client, corpus):
    c = corpus
    assert set(_ids(client, "-invoice")) == {c["hay"]["id"], c["hay2"]["id"], c["bread"]["id"]}
    assert set(_ids(client, "NOT invoice")) == set(_ids(client, "-invoice"))


def test_api_hashtags_in_expressions(client, corpus):
    c = corpus
    assert set(_ids(client, "#finance OR #barn")) == {c["hay"]["id"], c["hay2"]["id"], c["inv"]["id"], c["inv2"]["id"]}
    assert set(_ids(client, "invoice -#finance")) == set()
    assert set(_ids(client, "hay -#finance")) == {c["hay"]["id"], c["hay2"]["id"]}
    assert set(_ids(client, "-#finance -#barn")) == {c["bread"]["id"]}
    assert set(_ids(client, '"hay delivery" #finance')) == {c["inv"]["id"]}


def test_api_boolean_with_filters(client, corpus):
    c = corpus
    client.patch(f"/api/v1/items/{c['hay']['id']}", json={"pinned": True})
    assert _ids(client, "hay OR plumber", "pinned=true") == [c["hay"]["id"]]
    assert set(_ids(client, "hay OR plumber", "tag=finance")) == {c["inv"]["id"], c["inv2"]["id"]}
    client.delete(f"/api/v1/items/{c['hay2']['id']}")
    assert c["hay2"]["id"] not in _ids(client, "hay OR late")
    assert _ids(client, "hay OR late", "trash=true") == [c["hay2"]["id"]]
    client.post("/api/v1/items/bulk", json={"ids": [c["bread"]["id"]], "action": "archive"})
    assert _ids(client, "banana OR bread") == []
    assert _ids(client, "banana OR bread", "archived=true") == [c["bread"]["id"]]
    assert _ids(client, "hay OR plumber", "start=2000-01-01&end=2000-01-02") == []
    assert c["hay"]["id"] in _ids(client, "hay OR plumber", "start=2000-01-01&end=2100-01-01")
    assert _ids(client, '"hay delivery" today')  # date phrase outside quotes still applies
    assert _ids(client, '"last 7 days"') == []  # inside quotes it is literal text, not a date filter


def test_api_fields_and_odd_queries(client, cap):
    f = client.post("/api/v1/capture?sync=true", files={"file": ("n.txt", b"zyxwvu secret manual", "text/plain")}).json()
    c = cap("- buy gizmoblast now\n- other")
    assert _ids(client, '"secret manual"') == [f["id"]]
    assert _ids(client, '"gizmoblast now"') == [c["id"]]
    for q in ['""', "AND", "OR", "NOT", "-", 'a AND', '"unbalanced', "((", "))", '") OR ("', "'; DROP TABLE items; --", 'x NEAR/2 y', 'col:"x" OR *', "-" * 50, "(" * 400]:
        assert client.get("/api/v1/items", params={"q": q}).status_code == 200


def test_api_plain_searches_unchanged(client, corpus):
    c = corpus
    assert set(_ids(client, "hay delivery")) == {c["hay"]["id"], c["hay2"]["id"], c["inv"]["id"]}  # words still OR-ed, strict filter
    assert set(_ids(client, "plumber banana")) == {c["inv2"]["id"], c["bread"]["id"]}
    assert set(_ids(client, "hay #barn")) == {c["hay"]["id"], c["hay2"]["id"]}  # typed tag = exact required tag
    assert set(_ids(client, "#finance")) == {c["inv"]["id"], c["inv2"]["id"]}
    assert set(_ids(client, "invoice today")) == {c["inv"]["id"], c["inv2"]["id"]}  # date phrase stripped, created today
    assert set(_ids(client, "hay and delivery")) == {c["hay"]["id"], c["hay2"]["id"], c["inv"]["id"]}  # lowercase and = word


def test_boolean_is_strict_with_embeddings(client, corpus, state):
    class Near:  # every stash looks similar to the query: meaning must still not add failing stashes
        ready = True
        def embed(self, t): return __import__("numpy").ones((len(t), 4), dtype="float32") / 2
        def embed_query(self, q): return __import__("numpy").ones(4, dtype="float32") / 2
    state.embedder = Near()
    state.repo._emb_drop(1)
    c = corpus
    assert set(_ids(client, '"hay delivery" -invoice')) == {c["hay"]["id"]}
    assert set(_ids(client, "banana AND zzznomatch")) == set()
