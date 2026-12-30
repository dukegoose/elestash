from fastapi.testclient import TestClient

from backend import main


def test_spa_served(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>Elestash</html>")
    (dist / "manifest.webmanifest").write_text('{"name":"Elestash"}')
    monkeypatch.setattr(main, "DIST", dist)
    from tests.conftest import FakeEmbedder, FakeTranscriber, make_settings
    c = TestClient(main.create_app(make_settings(tmp_path), FakeEmbedder(), FakeTranscriber()))
    assert "Elestash" in c.get("/").text
    assert c.get("/manifest.webmanifest").json()["name"] == "Elestash"
    assert "Elestash" in c.get("/some/client/route").text  # SPA fallback
    assert c.get("/api/v1/nope").status_code in (404, 401)
    assert c.get("/health").json()["status"] == "ok"
    assert c.get("/../../etc/passwd").status_code in (200, 404)  # never escapes DIST


def _client(tmp_path, monkeypatch, dist):
    monkeypatch.setattr(main, "DIST", dist)
    from tests.conftest import FakeEmbedder, FakeTranscriber, make_settings
    return TestClient(main.create_app(make_settings(tmp_path), FakeEmbedder(), FakeTranscriber()))


def test_cache_headers(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    for n in ("index.html", "sw.js", "theme.js", "manifest.webmanifest", "assets/app-abc.js"):
        (dist / n).write_text("x")
    c = _client(tmp_path, monkeypatch, dist)
    for p in ("/", "/index.html", "/sw.js", "/theme.js", "/manifest.webmanifest", "/deep/route"):
        assert c.get(p).headers["cache-control"] == "no-cache", p
    assert c.get("/manifest.webmanifest").headers["content-type"].startswith("application/manifest+json")
    assert "immutable" in c.get("/assets/app-abc.js").headers["cache-control"]
    assert c.get("/assets/missing.js").status_code == 404
    assert c.get("/api/v1/nope").headers.get("cache-control") == "private, no-store"


def test_manifest_file():
    import json
    from pathlib import Path
    pub = Path(__file__).resolve().parent.parent / "frontend" / "public"
    m = json.loads((pub / "manifest.webmanifest").read_text())
    assert m["id"] == "/" and m["lang"] == "en" and m["categories"] == ["productivity"] and m["scope"] == "/"
    assert {s["url"] for s in m["shortcuts"]} == {"/?stash=note", "/?search=1"}
    for i in m["icons"] + [i for s in m["shortcuts"] for i in s["icons"]]:
        assert (pub / i["src"].lstrip("/")).is_file()
    assert m["share_target"]["method"] == "GET" and set(m["share_target"]["params"]) == {"title", "text", "url"}
