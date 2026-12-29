import http.server
import socket
import threading

import pytest

from backend import egress_proxy, media, security


def _via_proxy(request: bytes) -> bytes:
    port = egress_proxy.ensure_started()
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(request)
        buf = b""
        while chunk := s.recv(4096):
            buf += chunk
            if b"\r\n\r\n" in buf and len(buf) > 40:
                break
        return buf


def _resolve_to(monkeypatch, ip):
    monkeypatch.setattr(security, "resolve_host", lambda host, port: [ip])


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1"])
def test_connect_to_private_is_403(monkeypatch, ip):
    _resolve_to(monkeypatch, ip)
    assert _via_proxy(b"CONNECT evil.example:443 HTTP/1.1\r\nHost: evil.example:443\r\n\r\n").startswith(b"HTTP/1.1 403")


def test_any_blocked_address_blocks(monkeypatch):
    monkeypatch.setattr(security, "resolve_host", lambda h, p: ["93.184.216.34", "10.0.0.1"])
    with pytest.raises(egress_proxy.Blocked):
        egress_proxy.connect_checked("mixed.example", 443)


def test_public_target_passes_check_and_is_pinned(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    seen = []
    monkeypatch.setattr(socket, "create_connection", lambda addr, timeout=None: seen.append(addr) or socket.socket())
    egress_proxy.connect_checked("example.com", 443).close()
    assert seen == [("93.184.216.34", 443)]


def test_disallowed_port(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    assert _via_proxy(b"CONNECT example.com:22 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")


def test_plain_http_to_local_server_refused():
    class H(http.server.BaseHTTPRequestHandler):
        hit = False

        def do_GET(self):
            H.hit = True
            self.send_response(200); self.end_headers(); self.wfile.write(b"secret")

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        # port 80/443 only -> refused on port; a real-port-80 attempt is refused on address
        assert _via_proxy(f"GET http://127.0.0.1:{port}/ HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()).startswith(b"HTTP/1.1 403")
        assert _via_proxy(b"GET http://localhost/ HTTP/1.1\r\nHost: localhost\r\n\r\n").startswith(b"HTTP/1.1 403")
        assert not H.hit
    finally:
        srv.shutdown()


def test_process_video_link_uses_proxy(monkeypatch):
    import yt_dlp
    opts = []

    class Fake:
        def __init__(self, o):
            opts.append(o)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, *a, **k):
            return {"title": "t", "duration": 5}

        def download(self, *a):
            pass

    _resolve_to(monkeypatch, "93.184.216.34")
    monkeypatch.setattr(yt_dlp, "YoutubeDL", Fake)

    class T:
        def transcribe(self, p):
            return ""

    media.process_video_link("https://www.youtube.com/watch?v=x", T(), 10)
    assert opts and all(o["proxy"] == f"http://127.0.0.1:{egress_proxy.ensure_started()}" for o in opts)


def test_non_video_host_rejected(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    with pytest.raises(security.SSRFError):
        media.process_video_link("https://example.com/v.mp4", None, 10)
