import hashlib
import re
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app

MODEL_CACHE = Path(__file__).resolve().parent.parent / ".pytest_cache" / "models"
PW = "correct horse battery"
SETUP_CODE = "test-setup-code-1234"


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder so non-semantic tests never load ONNX."""
    ready = True

    def _v(self, t):
        v = np.zeros(128, dtype=np.float32)
        for w in re.findall(r"\w+", t.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 128] += 1
        return v / (np.linalg.norm(v) or 1)

    def embed(self, texts):
        return np.stack([self._v(t) for t in texts])

    def embed_query(self, q):
        return self._v(q)


class FakeTranscriber:
    ready = True

    def transcribe(self, path):
        return "fake transcript about quarterly budget"


@pytest.fixture(autouse=True)
def no_network_update_check(monkeypatch):
    """Any real outbound request from the update checker fails the test."""
    import httpx
    hits = []

    async def blocked(self, request):
        hits.append(str(request.url))
        raise httpx.ConnectError("network disabled in tests")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", blocked)
    yield
    assert not hits, f"unmocked network fetch: {hits}"


def make_settings(tmp_path, **kw):
    kw.setdefault("setup_code", SETUP_CODE)
    return Settings(data_dir=tmp_path / "data", max_upload_mb=1, disable_background=True, _env_file=None, **kw)


def setup_admin(c, username="admin", password=PW, code=SETUP_CODE):
    """POST the first-run setup the way the web form does; returns the response."""
    return c.post("/api/v1/auth/setup", json={"username": username, "password": password, "setup_code": code})


@pytest.fixture
def app(tmp_path):
    return create_app(make_settings(tmp_path), embedder=FakeEmbedder(), transcriber=FakeTranscriber())


@pytest.fixture
def state(app):
    return app.state.cap


@pytest.fixture
def anon(app):
    return TestClient(app)


@pytest.fixture
def client(app):
    """Logged-in admin (cookie session)."""
    c = TestClient(app)
    assert setup_admin(c).status_code == 201
    return c


@pytest.fixture
def make_token(client, app):
    def _make(*scopes, name="t"):
        r = client.post("/api/v1/auth/tokens", json={"name": name, "scopes": list(scopes)})
        assert r.status_code == 201, r.text
        return r.json()["token"], r.json()["id"]
    return _make


def bearer(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def cap(client):
    def _cap(text="", **kw):
        r = client.post("/api/v1/capture?sync=true", json={"text": text, **kw})
        assert r.status_code == 201, r.text
        return r.json()
    return _cap


def tagnames(item):
    return {t["name"] for t in item["tags"]}
