"""Loopback-only filtering forward proxy for yt-dlp (SSRF guard for every connection it makes).

Every CONNECT / plain-HTTP request is resolved here, refused (403) if any address is non-public,
and then connected to the validated IP directly so DNS cannot change between check and connect."""
import selectors
import socket
import socketserver
import threading
from urllib.parse import urlsplit

from . import security

ALLOWED_PORTS = (80, 443)
MAX_HEADERS = 100
MAX_BODY_BYTES = 10 * 1024 * 1024
MAX_HTTP_BYTES = 200 * 1024 * 1024  # cap on a plain-HTTP response; HTTPS tunnels are opaque (yt-dlp max_filesize applies)
HOP_BY_HOP = {"proxy-connection", "proxy-authorization", "proxy-authenticate", "connection", "keep-alive",
              "te", "trailer", "transfer-encoding", "upgrade"}
_lock = threading.Lock()
_server: "socketserver.ThreadingTCPServer | None" = None


class Blocked(Exception):
    pass


def connect_checked(host: str, port: int, timeout: float = 20) -> socket.socket:
    """Resolve, require ALL addresses public, connect to the first reachable validated IP."""
    if port not in ALLOWED_PORTS:
        raise Blocked(f"port {port} not allowed")
    try:
        ips = security.resolve_host(host, port)
    except security.SSRFError as e:
        raise Blocked(str(e)) from e
    if not ips or any(security._ip_blocked(i) for i in ips):
        raise Blocked("target resolves to a non-public address")
    last: Exception = OSError("no address")
    for ip in ips:
        try:
            return socket.create_connection((ip, port), timeout=timeout)
        except OSError as e:
            last = e
    raise last


def _split_hostport(target: str) -> tuple[str, int]:
    host, _, port = target.rpartition(":")
    if not host or not port.isdigit():
        raise Blocked("bad CONNECT target")
    return host.strip("[]"), int(port)


class _Handler(socketserver.StreamRequestHandler):
    timeout = 60

    def _reply(self, code: int, msg: str):
        msg = msg.replace("\r", " ").replace("\n", " ")
        body = msg.encode()
        self.wfile.write(f"HTTP/1.1 {code} {msg}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)

    def handle(self):
        try:
            line = self.rfile.readline(65537).decode("latin-1").strip()
            method, target, _ver = line.split(" ", 2)
            headers: list[tuple[str, str]] = []
            while (h := self.rfile.readline(65537).decode("latin-1").rstrip("\r\n")):
                k, _, v = h.partition(":")
                headers.append((k.strip(), v.strip()))
                if len(headers) > MAX_HEADERS:
                    raise Blocked("too many headers")
            if method == "CONNECT":
                host, port = _split_hostport(target)
                up = connect_checked(host, port)
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self.wfile.flush()
                self._relay(up)
                return
            p = urlsplit(target)
            if p.scheme != "http" or not p.hostname:
                raise Blocked("only absolute http:// proxy requests are supported")
            up = connect_checked(p.hostname, p.port or 80)
            try:
                self._forward(up, method, p, headers)
            except BaseException:
                up.close()  # _relay closes it itself; double close is harmless
                raise
        except Blocked as e:
            self._reply(403, f"Forbidden: {e}")
        except (OSError, ValueError):
            try:
                self._reply(502, "Bad Gateway")
            except OSError:
                pass

    def _relay(self, up: socket.socket, limit: int | None = None):
        sent = 0
        sel = selectors.DefaultSelector()
        sel.register(self.connection, selectors.EVENT_READ)
        sel.register(up, selectors.EVENT_READ)
        try:
            while True:
                r = [k.fileobj for k, _ in sel.select(60)]
                if not r:
                    return
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        return
                    (up if s is self.connection else self.connection).sendall(data)
                    if s is up:
                        sent += len(data)
                        if limit and sent > limit:
                            return
        finally:
            sel.close()
            up.close()

    def _forward(self, up: socket.socket, method: str, p, headers):
        path = (p.path or "/") + (f"?{p.query}" if p.query else "")
        drop = HOP_BY_HOP | {"host"}
        out = [f"{method} {path} HTTP/1.1", f"Host: {p.netloc.rsplit('@', 1)[-1]}", "Connection: close"]
        out += [f"{k}: {v}" for k, v in headers if k.lower() not in drop]
        n = int(next((v for k, v in headers if k.lower() == "content-length"), 0) or 0)  # ValueError -> 502
        if not 0 <= n <= MAX_BODY_BYTES:
            raise Blocked("request body too large")
        up.sendall(("\r\n".join(out) + "\r\n\r\n").encode("latin-1"))
        while n > 0:
            chunk = self.rfile.read(min(65536, n))
            if not chunk:
                break
            up.sendall(chunk)
            n -= len(chunk)
        # the response is relayed verbatim (upstream sends Connection: close); only upstream->client bytes are capped
        self._relay(up, limit=MAX_HTTP_BYTES)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def ensure_started() -> int:
    """Start the proxy once per process on 127.0.0.1 (ephemeral port); return the port."""
    global _server
    with _lock:
        if _server is None:
            _server = _Server(("127.0.0.1", 0), _Handler)
            threading.Thread(target=_server.serve_forever, name="egress-proxy", daemon=True).start()
        return _server.server_address[1]
