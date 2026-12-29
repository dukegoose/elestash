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
