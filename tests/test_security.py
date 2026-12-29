import httpx
import pytest

from backend import security
from backend.security import SSRFError

BLOCKED = ["http://127.0.0.1/", "http://localhost/", "http://10.0.0.1/", "http://192.168.1.1/", "http://172.16.0.1/",
           "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[fd00::1]/", "http://[::ffff:127.0.0.1]/",
           "http://0.0.0.0/", "file:///etc/passwd", "ftp://example.com/", "gopher://x/"]


@pytest.mark.parametrize("url", BLOCKED)
def test_ssrf_blocks(url):
    with pytest.raises(SSRFError):
        security.check_url(url)


def test_ssrf_blocks_hostname_resolving_private(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34", "10.0.0.5"])  # any private A record
    with pytest.raises(SSRFError):
        security.check_url("http://sneaky.example/")


def _mock(monkeypatch, routes):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: routes[h])


def test_redirect_to_private_ip_blocked(monkeypatch):
    _mock(monkeypatch, {"public.example": ["93.184.216.34"], "169.254.169.254": ["169.254.169.254"]})
    hops = []

    def handler(req):
        hops.append(str(req.url))
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
    with pytest.raises(SSRFError):
        security.safe_fetch("http://public.example/", transport=httpx.MockTransport(handler))
    assert len(hops) == 1  # the private hop was never requested


def test_redirect_to_private_hostname_blocked(monkeypatch):
    _mock(monkeypatch, {"public.example": ["93.184.216.34"], "internal.example": ["10.0.0.5"]})
    t = httpx.MockTransport(lambda r: httpx.Response(301, headers={"location": "http://internal.example/admin"}))
    with pytest.raises(SSRFError):
        security.safe_fetch("http://public.example/", transport=t)


def test_safe_fetch_pins_ip_and_follows_public_redirect(monkeypatch):
    _mock(monkeypatch, {"a.example": ["93.184.216.34"], "b.example": ["93.184.216.35"]})
    seen = []

    def handler(req):
        seen.append((req.url.host, req.headers["host"]))
        if req.headers["host"] == "a.example":
            return httpx.Response(302, headers={"location": "http://b.example/x"})
        return httpx.Response(200, text="hello")
    r = security.safe_fetch("http://a.example/", transport=httpx.MockTransport(handler))
    assert r.text == "hello"
    assert seen == [("93.184.216.34", "a.example"), ("93.184.216.35", "b.example")]


def test_safe_fetch_size_cap(monkeypatch):
    _mock(monkeypatch, {"a.example": ["93.184.216.34"]})
    t = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 5000))
    with pytest.raises(SSRFError):
        security.safe_fetch("http://a.example/", max_bytes=1000, transport=t)


def test_redirect_loop_limited(monkeypatch):
    _mock(monkeypatch, {"a.example": ["93.184.216.34"]})
    t = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "http://a.example/"}))
    with pytest.raises(SSRFError):
        security.safe_fetch("http://a.example/", transport=t)


def test_capture_private_link_never_fetched(client, cap, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")
    monkeypatch.setattr("httpx.Client.stream", boom)
    it = cap(url="http://169.254.169.254/latest/meta-data/")
    assert it["processing_status"] == "partial"
    assert "non-public" in str(it["meta"]["processing_errors"])


def test_fernet_roundtrip_and_key_binding():
    f1, f2 = security.make_fernet("k1"), security.make_fernet("k2")
    tok = security.encrypt(f1, "hunter2")
    assert "hunter2" not in tok and security.decrypt(f1, tok) == "hunter2"
    assert security.decrypt(f2, tok) == ""


# ---------- uploads ----------
def test_upload_validation_unit():
    u = security.validate_upload("../../etc/passwd.txt", "text/plain")
    assert u.original_name == "passwd.txt" and ".." not in u.stored_name and len(u.stored_id) == 32
    assert security.sanitize_filename("..\\..\\win\\evil name?.txt") == "evil name_.txt"
    for name, ct in [("x.html", "text/html"), ("x.svg", "image/svg+xml"), ("x.exe", None), ("noext", None), ("x.php.png.js", None)]:
        with pytest.raises(security.UploadError):
            security.validate_upload(name, ct)
    with pytest.raises(security.UploadError):
        security.validate_upload("pic.png", "text/html")  # MIME/extension mismatch
    security.validate_upload("pic.png", "application/octet-stream")  # generic MIME ok (iOS Shortcuts)


def test_oversized_upload_rejected_and_cleaned(client, state):
    r = client.post("/api/v1/capture", files={"file": ("big.txt", b"x" * (2 * 1024 * 1024), "text/plain")})
    assert r.status_code == 413
    assert list(state.settings.upload_dir.iterdir()) == []
    assert client.get("/api/v1/items").json()["items"] == []


def test_traversal_filename_sanitized_and_uuid_storage(client, state):
    r = client.post("/api/v1/capture?sync=true", files={"file": ("../../../etc/evil.txt", b"hello file", "text/plain")})
    assert r.status_code == 201
    a = r.json()["assets"][0]
    assert a["filename"] == "evil.txt"
    stored = [p.name for p in state.settings.upload_dir.iterdir()]
    assert stored == [f"{a['id']}.txt"] and len(a["id"]) == 32
    assert not (state.settings.data_dir.parent / "etc").exists()


def test_bad_upload_types_rejected(client, state):
    assert client.post("/api/v1/capture", files={"file": ("x.html", b"<script>", "text/html")}).status_code == 415
    assert client.post("/api/v1/capture", files={"file": ("x.png", b"zzz", "text/html")}).status_code == 415
    assert list(state.settings.upload_dir.iterdir()) == []


def test_media_download_headers(client):
    it = client.post("/api/v1/capture?sync=true", files={"file": ("n.txt", b"hello", "text/plain")}).json()
    r = client.get(it["assets"][0]["url"])
    assert r.status_code == 200 and r.content == b"hello"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"].startswith("sandbox; default-src 'none'")
    assert client.get("/api/v1/media/" + "0" * 32).status_code == 404
    assert client.get("/api/v1/media/..%2f..%2fetc%2fpasswd").status_code == 404


def test_legacy_secret_and_cookie_compat():
    old = security._fernet("k1", b"capture-app connector secrets").encrypt(b"hunter2").decode()
    assert security.decrypt(security.make_fernet("k1"), old) == "hunter2"
    assert security.decrypt(security.make_fernet("k1"), security.encrypt(security.make_fernet("k1"), "x")) == "x"


def test_db_path_legacy(tmp_path):
    from backend.config import Settings
    assert Settings(data_dir=tmp_path).db_path.name == "elestash.db"
    (tmp_path / "capture.db").touch()
    assert Settings(data_dir=tmp_path).db_path.name == "capture.db"
    (tmp_path / "elestash.db").touch()
    assert Settings(data_dir=tmp_path).db_path.name == "elestash.db"


# ---------- batch 1 hardening ----------
def test_origin_ok_case_and_referer():
    ok = security.origin_ok
    assert ok("POST", {"origin": "http://Example.COM"}, "example.com")
    assert not ok("POST", {"origin": "http://evil.com"}, "example.com")
    assert not ok("POST", {"referer": "http://evil.com/x"}, "example.com")
    assert ok("POST", {"referer": "http://EXAMPLE.com/x"}, "example.com")
    assert not ok("POST", {"referer": "/relative"}, "example.com")
    assert ok("POST", {}, "example.com")  # TestClient-style: no headers at all


def test_rate_limiter_prunes_and_caps():
    rl = security.RateLimiter(max_fails=2, window=300)
    rl.max_keys = 3
    for k in "abcd":
        rl.fail(k)
    assert len(rl._f) == 3 and "a" not in rl._f
    rl.window = -1
    assert not rl.blocked("b") and "b" not in rl._f


def test_check_url_bad_port():
    with pytest.raises(SSRFError):
        security.check_url("http://example.com:99999/")
    with pytest.raises(SSRFError):
        security.check_url("http://example.com:abc/")


def test_link_preview_og_image_validated(monkeypatch):
    from backend import media
    page = '<html><head><title>t</title><meta property="og:image" content="%s"></head><body>hi</body></html>'

    def run(img, public=True):
        resp = httpx.Response(200, headers={"content-type": "text/html"}, content=(page % img).encode(),
                              request=httpx.Request("GET", "https://site.example/a/b"))
        monkeypatch.setattr(security, "safe_fetch", lambda u: resp)
        monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34"] if public else ["10.0.0.5"])
        return media.link_preview("https://site.example/a/b")["image"]

    assert run("/pic.png") == "https://site.example/pic.png"
    assert run("javascript:alert(1)") == ""
    assert run("data:image/png;base64,AAAA") == ""
    assert run("/pic.png", public=False) == ""


def test_csp_and_permissions_policy_headers(client):
    r = client.get("/health")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "camera=()" in r.headers["permissions-policy"] and "microphone=(self)" in r.headers["permissions-policy"]


class _Chunks(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.read, self.closed = chunks, 0, False

    def __iter__(self):
        for c in self.chunks:
            self.read += 1
            yield c

    def close(self):
        self.closed = True


@pytest.mark.parametrize("max_bytes,expected,reads", [(5, b"abcde", 2), (6, b"abcdef", 2), (0, b"", 0)])
def test_safe_post_stops_reading_at_max_bytes(monkeypatch, max_bytes, expected, reads):
    _mock(monkeypatch, {"push.example": ["93.184.216.34"]})
    stream = _Chunks([b"abc", b"def", b"ghi", b"jkl"])
    t = httpx.MockTransport(lambda req: httpx.Response(201, stream=stream))
    r = security.safe_post("https://push.example/x", b"{}", {}, max_bytes=max_bytes, transport=t)
    assert (r.status_code, r.content) == (201, expected)
    assert stream.read == reads and stream.closed
