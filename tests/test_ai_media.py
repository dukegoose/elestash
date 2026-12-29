import json

import httpx
import pytest

from backend import media, security
from backend.service import connector_config

from .conftest import tagnames

SECRET_KEY = "sk-live-SUPERSECRET123"


def test_settings_never_return_secrets(client, state):
    r = client.put("/api/v1/settings/connectors/ai", json={"enabled": True, "base_url": "http://llm.lan/v1", "api_key": SECRET_KEY, "model": "m"})
    assert r.json()["api_key_set"] is True and "api_key" not in r.json()
    client.put("/api/v1/settings/connectors/telegram", json={"bot_token": "123:BOTSECRET", "allowed_user_ids": [1]})
    client.put("/api/v1/settings/connectors/imap", json={"password": "imap-pw-secret", "host": "imap.x.com"})
    body = client.get("/api/v1/settings").text
    for s in (SECRET_KEY, "BOTSECRET", "imap-pw-secret"):
        assert s not in body
    c = json.loads(body)["connectors"]
    assert c["ai"]["api_key_set"] and c["telegram"]["bot_token_set"] and c["imap"]["password_set"] and c["imap"]["host"] == "imap.x.com"
    raw = " ".join(r["value"] for r in state.repo.q("SELECT value FROM kv"))
    assert SECRET_KEY not in raw and "BOTSECRET" not in raw and "imap-pw-secret" not in raw  # encrypted at rest
    assert connector_config(state, "ai")["api_key"] == SECRET_KEY
    client.put("/api/v1/settings/connectors/ai", json={"api_key": "", "model": "m2"})  # blank keeps secret
    assert connector_config(state, "ai")["api_key"] == SECRET_KEY
    assert client.put("/api/v1/settings/connectors/nope", json={}).status_code == 404


def test_connectors_off_by_default(client):
    c = client.get("/api/v1/settings").json()["connectors"]
    assert not any(c[n]["enabled"] for n in c)


def test_prefs(client):
    assert client.put("/api/v1/settings", json={"theme": "dark", "timezone": "Europe/Paris", "preferences": {"x": 1}}).json()["theme"] == "dark"
    assert client.put("/api/v1/settings", json={"timezone": "Mars/Base"}).status_code == 422
    assert client.put("/api/v1/settings", json={"theme": "neon"}).status_code == 422
    assert client.get("/api/v1/settings").json()["timezone"] == "Europe/Paris"


@pytest.fixture
def fake_llm(monkeypatch):
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json})
        ids = [int(x) for x in __import__("re").findall(r"^\[(\d+)\]", json["messages"][0]["content"], __import__("re").M)]
        return httpx.Response(200, json={"choices": [{"message": {"content": f"Answer from [{ids[0]}] and bogus [999]" if ids else "none"}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr("backend.ai_client.httpx.post", post)
    return calls


def _enable(client):
    client.put("/api/v1/settings/connectors/ai", json={"enabled": True, "base_url": "http://llm.lan/v1/", "api_key": SECRET_KEY, "model": "m"})


def test_ai_disabled_by_default(client):
    assert client.post("/api/v1/ai/ask", json={"question": "hi"}).status_code == 400
    assert client.post("/api/v1/settings/test-ai").status_code == 502


def test_ai_local_only_items_never_sent(client, cap, fake_llm, state):
    pub = cap("The wifi password hint is the dog name Biscuit")
    priv = cap("PRIVATE-DIARY wifi password is hunter2", local_only=True)
    _enable(client)
    r = client.post("/api/v1/ai/ask", json={"question": "what is the wifi password"})
    assert r.status_code == 200, r.text
    out = r.json()
    sent = json.dumps(fake_llm[0]["json"])
    assert "PRIVATE-DIARY" not in sent and "hunter2" not in sent and "Biscuit" in sent
    assert out["cited_item_ids"] == [pub["id"]] and priv["id"] not in out["context_item_ids"]  # bogus [999] dropped
    assert fake_llm[0]["url"] == "http://llm.lan/v1/chat/completions"
    assert fake_llm[0]["headers"]["Authorization"] == f"Bearer {SECRET_KEY}"
    # audit log: provider/action/ids only; no content, no secrets
    log = state.repo.q("SELECT * FROM ai_audit_logs")
    assert len(log) == 1 and json.loads(log[0]["item_ids"]) == [pub["id"]] and log[0]["action"] == "ask" and log[0]["ok"] == 1
    flat = json.dumps(log)
    assert SECRET_KEY not in flat and "Biscuit" not in flat and "m" in log[0]["provider"]
    # toggling an item to local_only removes it
    client.patch(f"/api/v1/items/{pub['id']}", json={"local_only": True})
    out = client.post("/api/v1/ai/ask", json={"question": "what is the wifi password"}).json()
    assert out["context_item_ids"] == [] and len(fake_llm) == 1  # no LLM call at all without context


def test_build_context_defence_in_depth():
    from backend.ai_client import build_context
    items = [dict(id=1, title="a", body="ok", content="", checklist=[], local_only=False),
             dict(id=2, title="b", body="LEAK", content="", checklist=[], local_only=True)]
    ctx, ids = build_context(items)
    assert ids == [1] and "LEAK" not in ctx


def test_ai_failure_is_loud_and_audited(client, cap, monkeypatch, state):
    cap("some note about taxes")
    _enable(client)
    monkeypatch.setattr("backend.ai_client.httpx.post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down " + SECRET_KEY)))
    r = client.post("/api/v1/ai/ask", json={"question": "taxes"})
    assert r.status_code == 502 and SECRET_KEY not in r.text  # no silent failover, no secret leak
    assert state.repo.q("SELECT ok FROM ai_audit_logs")[0]["ok"] == 0


# ---------- media pipeline ----------
def test_pipeline_extracts_text_and_transcribes(client, state):
    r = client.post("/api/v1/capture?sync=true", files={"file": ("memo.m4a", b"audio", "audio/mp4")}).json()
    assert "quarterly budget" in client.get(f"/api/v1/items/{r['id']}").json()["content"]
    assert r["processing_status"] == "ready"
    assert [i["id"] for i in client.get("/api/v1/items?q=quarterly").json()["items"]] == [r["id"]]


def test_pdf_extraction(client):
    stream = b"BT /F1 24 Tf 72 700 Td (Hello PDF zebracrossing) Tj ET"
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offs)
    pdf += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % x
    it = client.post("/api/v1/capture?sync=true", files={"file": ("doc.pdf", pdf, "application/pdf")}).json()
    assert it["processing_status"] == "ready"
    assert [i["id"] for i in client.get("/api/v1/items?q=zebracrossing").json()["items"]] == [it["id"]]


def test_broken_pdf_is_partial_not_fatal(client):
    it = client.post("/api/v1/capture?sync=true", files={"file": ("bad.pdf", b"not a pdf", "application/pdf")}).json()
    assert it["processing_status"] == "partial" and it["meta"]["processing_errors"]


def test_link_preview_extraction(client, cap, monkeypatch):
    html = ("<html><head><title>T</title><meta property='og:title' content='Great Article'>"
            "<meta property='og:description' content='desc'></head><body><article><h1>Great Article</h1>"
            + "<p>Octopuses have three hearts and blue blood.</p>" * 8 + "</article></body></html>")
    monkeypatch.setattr(security, "safe_fetch", lambda url, **k: httpx.Response(200, headers={"content-type": "text/html"}, text=html))
    it = cap(url="https://example.org/octopus")
    assert it["title"] == "Great Article" and it["meta"]["description"] == "desc" and "three hearts" in it["content"]
    assert [i["id"] for i in client.get("/api/v1/items?q=octopuses").json()["items"]] == [it["id"]]


def test_link_previews_can_be_disabled(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from .conftest import FakeEmbedder, FakeTranscriber, PW, make_settings
    monkeypatch.setattr(security, "safe_fetch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    c = TestClient(create_app(make_settings(tmp_path, disable_link_previews=True), FakeEmbedder(), FakeTranscriber()))
    c.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
    r = c.post("/api/v1/capture?sync=true", json={"url": "https://example.org/x"}).json()
    assert r["processing_status"] == "ready" and r["title"] == "https://example.org/x"


def test_video_link_with_captions(cap, monkeypatch):
    monkeypatch.setattr(media, "process_video_link", lambda url, tr, mb: {
        "title": "Cool Video", "description": "d", "uploader": "u", "duration": 60, "text": "captions about falconry", "method": "captions", "error": None})
    it = cap(url="https://www.youtube.com/watch?v=abc")
    assert it["title"] == "Cool Video" and it["processing_status"] == "ready" and it["meta"]["method"] == "captions"
    assert "needs-media" not in tagnames(it) and "youtube" in tagnames(it)


def test_video_link_blocked_falls_back(cap, monkeypatch):
    monkeypatch.setattr(media, "process_video_link", lambda url, tr, mb: {
        "title": "Reel", "description": "", "uploader": "", "duration": None, "text": "", "method": None, "error": "login required"})
    it = cap(url="https://www.instagram.com/reel/xyz/")
    assert it["url"] == "https://www.instagram.com/reel/xyz/" and it["title"] == "Reel"
    assert it["processing_status"] == "partial" and "needs-media" in tagnames(it)


def test_video_link_ssrf_guard():
    with pytest.raises(security.SSRFError):
        media.process_video_link("http://127.0.0.1/video.mp4", None, 10)


def test_vtt_parser():
    vtt = "WEBVTT\nKind: captions\n\n00:00:01.000 --> 00:00:02.000\nhello <c>there</c>\n\n00:00:02.000 --> 00:00:03.000\nhello there\nworld\n"
    assert media._vtt_to_text(vtt) == "hello there world"


def test_async_worker_pipeline(app):
    """Real lifespan: capture returns 201 immediately with pending status; the queue then finishes it."""
    import time
    from fastapi.testclient import TestClient
    from .conftest import PW
    app.state.cap.settings.disable_background = False
    with TestClient(app) as c:
        c.post("/api/v1/auth/setup", json={"username": "a", "password": PW})
        r = c.post("/api/v1/capture", json={"text": "async note about zeppelins"})
        assert r.status_code == 201 and r.json()["processing_status"] in ("pending", "processing", "ready")
        for _ in range(50):
            it = c.get(f"/api/v1/items/{r.json()['id']}").json()
            if it["processing_status"] == "ready":
                break
            time.sleep(0.1)
        assert it["processing_status"] == "ready"
        assert app.state.cap.repo.get_item(it["user_id"], it["id"]) and app.state.cap.repo.embedding_rows(it["user_id"], {})


def test_health_and_spa(client, anon, app, tmp_path, monkeypatch):
    h = anon.get("/health").json()
    assert h["status"] == "ok" and h["version"] and "embedding" in h["models"]
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>spa</html>")
    (dist / "app.js").write_text("js")
    monkeypatch.setattr("backend.main.DIST", dist)
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from .conftest import FakeEmbedder, make_settings
    c = TestClient(create_app(make_settings(tmp_path / "x"), FakeEmbedder()))
    assert c.get("/some/route").text == "<html>spa</html>" and c.get("/app.js").text == "js"
    assert c.get("/api/v1/nothing").status_code == 404 and c.get("/..%2f..%2fetc/passwd").text == "<html>spa</html>"
