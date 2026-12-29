"""Batch B: POST /api/v1/extension/capture, idempotency, image download, worker preservation."""
import io
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import media, security
from backend.worker import process_item

from .conftest import bearer
from .test_extension import X, pair
from .test_multiuser import add_user

BASE = {"type": "page", "url": "https://example.com/a", "title": "T"}
IMG = "https://img.example.test/p.png"


def png(fmt="PNG"):
    b = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(b, fmt)
    return b.getvalue()


@pytest.fixture
def net(monkeypatch):
    """Mock network: every hostname resolves to a public IP; requests go to `routes[url] -> httpx.Response` and are logged."""
    log, routes = [], {}
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34"])
    real = security.safe_fetch

    def fetch(url, **kw):
        def handler(req):
            log.append(str(req.url))
            return routes.get(url, httpx.Response(404))
        return real(url, transport=httpx.MockTransport(handler), **kw)
    monkeypatch.setattr(security, "safe_fetch", fetch)
    monkeypatch.setattr(media, "link_preview", lambda u: log.append(("preview", u)) or {"title": "", "description": "", "image": "", "text": ""})
    routes["log"] = log
    return routes


@pytest.fixture
def tok(anon, client):
    return pair(anon, client)["token"]


def cap(anon, tok, body=None, key="k1", **kw):
    h = {**bearer(tok), **({"Idempotency-Key": key} if key else {})}
    return anon.post(f"{X}/capture", json=BASE if body is None else body, headers=h, **kw)


def item(client, iid):
    return client.get(f"/api/v1/items/{iid}").json()


def test_page_shape_and_meta(anon, client, tok, state):
    r = cap(anon, tok, {**BASE, "note": "n", "tags": ["Research"], "captured_at": "2026-12-29T17:00:00Z",
                        "metadata": {"description": "d", "language": "en"}})
    assert r.status_code == 201
    j = r.json()
    assert j == {"item_id": j["item_id"], "processing_status": "pending", "warnings": [], "path": f"/?open={j['item_id']}"}
    it = item(client, j["item_id"])
    assert it["source"] == "browser" and it["kind"] == "link" and it["url"] == BASE["url"] and it["body"] == "n"
    assert it["meta"]["browser"] == {"type": "page", "captured_at": "2026-12-29T17:00:00Z", "fetch_preview": True, "note": "n",
                                     "description": "d", "language": "en"}
    assert {t["name"] for t in it["tags"]} == {"browser", "link", "research"}
    assert it["processing_status"] == "pending"


def test_selection_body_and_meta(anon, client, tok):
    j = cap(anon, tok, {"type": "selection", "url": BASE["url"], "selection": "the quote", "note": "my note"}).json()
    it = item(client, j["item_id"])
    assert it["body"] == "the quote\n\nmy note" and it["title"] == "the quote"
    b = it["meta"]["browser"]
    assert b["selection"] == "the quote" and b["note"] == "my note" and b["fetch_preview"] is False


def test_link_and_defaults(anon, client, tok):
    j = cap(anon, tok, {"type": "link", "url": "http://example.com/x?y=1"}).json()
    it = item(client, j["item_id"])
    assert it["title"] == "http://example.com/x?y=1" and it["meta"]["browser"]["type"] == "link"


def test_image_download(anon, client, tok, net, state):
    net[IMG] = httpx.Response(200, content=png(), headers={"content-type": "application/octet-stream"})
    r = cap(anon, tok, {"type": "image", "url": "https://example.com/page", "image_url": IMG, "title": "pic"})
    assert r.status_code == 201 and r.json()["warnings"] == []
    it = item(client, r.json()["item_id"])
    assert it["kind"] == "image" and it["url"] == "https://example.com/page" and it["meta"]["browser"]["image_url"] == IMG
    a = it["assets"][0]
    assert a["filename"].endswith(".png") and a["mime"] == "image/png"
    assert client.get(a["url"]).content == png()


def test_image_extension_from_verified_format(anon, client, tok, net):
    net[IMG] = httpx.Response(200, content=png("GIF"), headers={"content-type": "image/png"})
    it = item(client, cap(anon, tok, {"type": "image", "url": BASE["url"], "image_url": IMG}).json()["item_id"])
    assert it["assets"][0]["filename"].endswith(".gif")


@pytest.mark.parametrize("resp,code", [
    (httpx.Response(200, content=b"<svg xmlns='http://www.w3.org/2000/svg'/>"), "image_unsupported_format"),
    (httpx.Response(200, content=png("BMP")), "image_unsupported_format"),
    (httpx.Response(200, content=b"x" * 2_000_000), "image_too_large"),  # max_upload_mb is 1 in tests
    (httpx.Response(403), "image_download_failed"),
])
def test_image_fallback_to_link(anon, client, tok, net, resp, code):
    net[IMG] = resp
    r = cap(anon, tok, {"type": "image", "url": BASE["url"], "image_url": IMG})
    assert r.status_code == 201 and r.json()["warnings"] == [code]
    it = item(client, r.json()["item_id"])
    assert it["kind"] == "link" and not it["assets"] and "needs-media" in {t["name"] for t in it["tags"]}
    assert it["meta"]["browser"]["image_url"] == IMG


@pytest.mark.parametrize("u", ["http://127.0.0.1/a.png", "http://localhost/a.png", "http://169.254.169.254/a.png", "http://10.0.0.5/a.png", "http://[::1]/a.png"])
def test_image_ssrf_blocked(anon, client, tok, u, monkeypatch):
    seen = []
    real = security.safe_fetch
    monkeypatch.setattr(security, "safe_fetch", lambda url, **kw: real(url, transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, content=png())), **kw))
    r = cap(anon, tok, {"type": "image", "url": BASE["url"], "image_url": u})
    assert r.status_code == 201 and r.json()["warnings"] == ["image_download_failed"] and not seen
    assert item(client, r.json()["item_id"])["kind"] == "link"


def test_idempotent_retry(anon, client, tok, state):
    a = cap(anon, tok)
    b = cap(anon, tok)
    assert a.status_code == 201 and b.status_code == 200 and a.json() == b.json()
    assert state.repo.q1("SELECT COUNT(*) n FROM items")["n"] == 1
    c = cap(anon, tok, {**BASE, "title": "other"})
    assert c.status_code == 409
    assert cap(anon, tok, key="k2").status_code == 201 and state.repo.q1("SELECT COUNT(*) n FROM items")["n"] == 2


def test_missing_or_bad_key(anon, tok):
    assert cap(anon, tok, key=None).status_code == 400
    assert cap(anon, tok, key="a b").status_code == 400
    assert cap(anon, tok, key="x" * 201).status_code == 400


def test_concurrent_identical(app, client, tok, state):
    codes, bar = [], threading.Barrier(6)

    def go():
        c = TestClient(app)
        bar.wait()
        codes.append(cap(c, tok).status_code)
    ts = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [200] * 5 + [201]
    assert state.repo.q1("SELECT COUNT(*) n FROM items")["n"] == 1


def test_deleted_item_retry_does_not_recreate(anon, client, tok, state):
    iid = cap(anon, tok).json()["item_id"]
    state.repo.x("DELETE FROM items WHERE id=?", iid)
    assert state.repo.q1("SELECT item_id FROM extension_captures")["item_id"] is None
    r = cap(anon, tok)
    assert r.status_code == 200 and r.json()["item_id"] == iid
    assert state.repo.q1("SELECT COUNT(*) n FROM items")["n"] == 0


def test_old_records_pruned(anon, tok, state):
    cap(anon, tok)
    state.repo.x("UPDATE extension_captures SET created_at='2000-01-01T00:00:00+00:00'")
    assert cap(anon, tok).status_code == 201  # past 90 days the key is free again


def test_keys_scoped_by_user(app, anon, client, tok, state):
    c2, bob = add_user(client, app)
    t2 = pair(anon, c2)["token"]
    a, b = cap(anon, tok), cap(anon, t2)
    assert a.status_code == b.status_code == 201 and a.json()["item_id"] != b.json()["item_id"]
    assert state.repo.get_item(bob, b.json()["item_id"])


def test_replay_returns_no_library_content(anon, tok):
    assert set(cap(anon, tok).json()) == {"item_id", "processing_status", "warnings", "path"}


def test_scopes_and_auth(anon, client, tok, make_token):
    for scopes, ok in ((["capture:write"], True), (["capture:write", "tags:read"], True), (["tags:read"], False), (["read"], False), (["admin"], True)):
        t = pair(anon, client, scopes)["token"] if "admin" not in scopes else make_token("admin")[0]
        assert (cap(anon, t, key="s" + "".join(scopes)).status_code == 201) is ok, scopes
    m, _ = make_token("capture:write")  # manual token works on the extension route
    assert cap(anon, m, key="m").status_code == 201
    assert cap(client, "", key="c").status_code == 401  # logged-in cookie session alone is not enough
    assert client.post(f"{X}/capture", json=BASE, headers={"Idempotency-Key": "c"}).status_code == 401
    assert anon.post(f"{X}/capture", json=BASE, headers={"Idempotency-Key": "c"}).status_code == 401


def test_paired_token_restricted_but_existing_capture_unchanged(anon, client, tok, make_token):
    assert anon.post("/api/v1/capture", json={"text": "hi #t"}, headers=bearer(tok)).status_code == 403
    m, _ = make_token("capture:write")
    r = anon.post("/api/v1/capture", json={"text": "hi #t page:Foo", "source": "api"}, headers=bearer(m))
    assert r.status_code == 201 and "t" in {t["name"] for t in r.json()["tags"]} and r.json()["source"] == "api"
    assert [p["name"] for p in r.json()["pages"]] == ["Foo"]
    assert anon.post("/api/v1/capture", json={"text": "x", "source": "browser"}, headers=bearer(m)).status_code == 201


@pytest.mark.parametrize("bad", [
    {"extra": 1}, {"type": "archive"}, {"url": "ftp://example.com/x"}, {"url": "javascript:alert(1)"}, {"url": "https://u:p@example.com/"},
    {"url": "https://example.com/" + "a" * 8200}, {"title": "t" * 501}, {"note": "n" * 10_001}, {"tags": ["a"] * 31}, {"tags": ["a" * 201]},
    {"tags": ["not valid!"]}, {"metadata": {"description": "d" * 1001}}, {"metadata": {"zzz": "x"}}, {"metadata": {"canonical_url": "file:///x"}},
    {"captured_at": "yesterday"}, {"selection": "unexpected"}, {"image_url": IMG}, {"type": "selection"}, {"type": "image"},
    {"type": "selection", "selection": "s" * 100_001}, {"local_only": "maybe"}, {"url": ""},
])
def test_validation(anon, tok, bad, state):
    assert cap(anon, tok, {**BASE, **bad}).status_code == 422
    assert state.repo.q1("SELECT COUNT(*) n FROM items")["n"] == 0
    assert state.repo.q1("SELECT COUNT(*) n FROM extension_captures")["n"] == 0


def test_limits_accepted(anon, tok):
    ok = {**BASE, "title": "t" * 500, "note": "n" * 10_000, "tags": [f"t{i}" for i in range(30)], "metadata": {"author": "a" * 1000}}
    assert cap(anon, tok, ok).status_code == 201
    assert cap(anon, tok, {"type": "selection", "url": BASE["url"], "selection": "s" * 100_000}, key="s").status_code == 201


def test_hostile_text_is_literal(anon, client, tok, state):
    evil = "page:Secret #sneaky <script>alert(1)</script>"
    state.repo.add_manual_tags(1, state.repo.x("INSERT INTO items(user_id,title,body,kind,source,created_at,updated_at) VALUES(1,'z','','note','web','x','x')"), ["budget"])
    j = cap(anon, tok, {"type": "selection", "url": BASE["url"], "title": evil, "selection": evil + " budget", "note": evil,
                        "metadata": {"description": evil, "author": "#a page:Q"}, "tags": ["ok"]}).json()
    it = item(client, j["item_id"])
    assert evil in it["title"] and it["body"].count(evil) == 2
    assert it["meta"]["browser"]["description"] == evil and it["meta"]["browser"]["author"] == "#a page:Q"
    assert {t["name"] for t in it["tags"]} == {"browser", "link", "ok"}
    assert it["pages"] == [] and state.repo.q1("SELECT COUNT(*) n FROM pages")["n"] == 0


def test_page_with_hostile_url_title_body_literal(anon, client, tok):
    j = cap(anon, tok, {**BASE, "title": "#x page:Y", "note": "page:Z #w"}).json()
    it = item(client, j["item_id"])
    assert it["title"] == "#x page:Y" and it["body"] == "page:Z #w" and it["pages"] == []


def test_default_capture_item_still_parses(state, client):
    from backend.service import capture_item
    it = capture_item(state, 1, text="hello #tag page:Pg", sync=False)
    assert "tag" in {t["name"] for t in it["tags"]} and [p["name"] for p in it["pages"]] == ["Pg"]


def test_fetch_preview_false_no_outbound(anon, client, tok, state, net, monkeypatch):
    monkeypatch.setattr(media, "process_video_link", lambda *a, **k: net["log"].append("video") or {"text": "", "error": "x"})
    for i, u in enumerate(["https://example.com/p", "https://www.youtube.com/watch?v=abc"]):
        iid = cap(anon, tok, {**BASE, "url": u, "fetch_preview": False}, key=f"f{i}").json()["item_id"]
        assert process_item(state, iid) in ("ready", "partial")
    assert net["log"] == []
    iid = cap(anon, tok, {**BASE, "url": "https://example.com/q"}, key="on").json()["item_id"]  # default for a page: fetch
    process_item(state, iid)
    assert net["log"] == [("preview", "https://example.com/q")]


def test_worker_preserves_browser_meta_and_image(anon, client, tok, state, net, monkeypatch):
    monkeypatch.setattr(media, "link_preview", lambda u: {"title": "Fetched", "description": "x", "image": "", "text": "body text"})
    net[IMG] = httpx.Response(200, content=png())
    j = cap(anon, tok, {"type": "image", "url": BASE["url"], "image_url": IMG, "metadata": {"author": "Me"}, "fetch_preview": True}).json()
    before = item(client, j["item_id"])
    path = state.settings.upload_dir / state.repo.get_asset(1, before["assets"][0]["id"])["stored_name"]
    raw = path.read_bytes()
    process_item(state, j["item_id"])
    after = item(client, j["item_id"])
    assert after["meta"]["browser"] == before["meta"]["browser"] and after["meta"]["title"] == "Fetched"
    assert [a["id"] for a in after["assets"]] == [a["id"] for a in before["assets"]] and path.read_bytes() == raw
    assert after["processing_status"] in ("ready", "partial")


def test_worker_submitted_after_commit(anon, client, tok, state):
    seen = []

    class W:
        def submit(self, iid):
            seen.append((iid, state.repo.q1("SELECT 1 x FROM extension_captures WHERE item_id=?", iid) is not None))
    state.worker = W()
    r = cap(anon, tok)
    cap(anon, tok)  # replay does not enqueue again
    assert seen == [(r.json()["item_id"], True)]
