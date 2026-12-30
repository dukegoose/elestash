"""Auth primitives, CSRF check, rate limiting, secret encryption, SSRF guard, upload validation."""
import base64
import hashlib
import ipaddress
import os
import re
import secrets
import socket
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

SESSION_COOKIE = "elestash_session"
LEGACY_SESSION_COOKIE = "capture_session"
SESSION_TTL = 30 * 24 * 3600
SCOPES = {"capture:write", "read", "admin", "tags:read"}

# ---------- passwords & tokens ----------
_ph = PasswordHasher()  # Argon2id by default


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


_hash_slots = threading.BoundedSemaphore(4)  # each Argon2id hash holds 64 MiB


def verify_password(h: str, pw: str) -> bool:
    with _hash_slots:
        try:
            return _ph.verify(h, pw)
        except (VerificationError, InvalidHashError):
            return False


def new_token(prefix: str = "cap") -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def hash_token(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


# ---------- CSRF ----------
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def origin_ok(method: str, headers, host: str) -> bool:
    """Cookie-authenticated state-changing requests must be same-origin."""
    if method in SAFE_METHODS:
        return True
    origin = headers.get("origin")
    if origin:
        return origin != "null" and urlsplit(origin).netloc.lower() == host.lower()
    referer = headers.get("referer")
    if referer:
        n = urlsplit(referer).netloc.lower()
        return bool(n) and n == host.lower()
    return headers.get("sec-fetch-site", "same-origin") in ("same-origin", "none")


# ---------- login rate limiter ----------
def rate_limit_ip(ip: str) -> str:
    """IPv6 clients rotate freely inside a /64, so limit the whole network."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    return str(ipaddress.ip_network(f"{a}/64", strict=False)) if a.version == 6 else ip


class RateLimiter:
    def __init__(self, max_fails: int = 5, window: int = 300):
        self.max, self.window = max_fails, window
        self._f: dict[str, deque] = {}
        self.max_keys = 10000

    def _prune(self, key):
        q, now = self._f.get(key), time.monotonic()
        if q is None:
            return deque()
        while q and now - q[0] > self.window:
            q.popleft()
        if not q:
            del self._f[key]
        return q

    def blocked(self, key: str) -> bool:
        return len(self._prune(key)) >= self.max

    def fail(self, key: str):
        self._prune(key)
        if key not in self._f:
            while len(self._f) >= self.max_keys:
                # evict the oldest key that is not locked out, so rotating IPs cannot flush active lockouts
                del self._f[next((k for k in self._f if len(self._f[k]) < self.max), next(iter(self._f)))]
            self._f[key] = deque()
        self._f[key].append(time.monotonic())

    def refund(self, key: str):
        """Undo one counted attempt (a successful login), leaving other attempts' count intact."""
        if self._f.get(key):
            self._f[key].pop()

    def reset(self, key: str):
        self._f.pop(key, None)


# ---------- Fernet for connector secrets ----------
def _fernet(secret_key: str, info: bytes) -> Fernet:
    k = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(secret_key.encode())
    return Fernet(base64.urlsafe_b64encode(k))


def make_fernet(secret_key: str) -> MultiFernet:
    """Encrypts with the Elestash key; also decrypts values stored under the pre-rename HKDF info."""
    return MultiFernet([_fernet(secret_key, b"elestash connector secrets"),
                        _fernet(secret_key, b"capture-app connector secrets")])


def session_cookie(request) -> str | None:
    """Current cookie, else the pre-rename one so existing sessions keep working."""
    return request.cookies.get(SESSION_COOKIE) or request.cookies.get(LEGACY_SESSION_COOKIE)


def encrypt(f: Fernet | MultiFernet, s: str) -> str:
    return f.encrypt(s.encode()).decode()


def decrypt(f: Fernet | MultiFernet, s: str) -> str:
    try:
        return f.decrypt(s.encode()).decode()
    except InvalidToken:
        return ""  # key changed; treat as unset


# ---------- SSRF guard ----------
class SSRFError(ValueError):
    pass


def resolve_host(host: str, port: int) -> list[str]:
    try:
        ips = dict.fromkeys(ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        return sorted(ips, key=lambda ip: ":" in ip)  # stable: IPv4 first, resolver order kept within a family
    except socket.gaierror as e:
        raise SSRFError(f"cannot resolve {host}") from e


def _ip_blocked(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    allow_raw = os.environ.get("ELESTASH_ALLOW_PROXY_NETS", "").strip()
    if allow_raw:
        for cidr in allow_raw.split(","):
            cidr = cidr.strip()
            if cidr and a in ipaddress.ip_network(cidr, strict=False):
                return False
    # not is_global covers loopback, RFC1918, link-local (incl. 169.254.169.254), CGNAT, IPv6 ULA, multicast...
    return not a.is_global or a.is_multicast


def check_url(url: str) -> tuple[str, list[str]]:
    """Validate scheme + resolve DNS; return (host, safe_ips). Raises SSRFError."""
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise SSRFError("only http(s) URLs are allowed")
    if p.username or p.password:
        raise SSRFError("credentials in URL not allowed")
    try:
        port = p.port
    except ValueError as e:
        raise SSRFError("invalid port") from e
    port = port or (443 if p.scheme == "https" else 80)
    ips = resolve_host(p.hostname, port)
    if not ips or any(_ip_blocked(i) for i in ips):
        raise SSRFError("URL resolves to a non-public address")
    return p.hostname, ips


def safe_fetch(url: str, *, max_bytes: int = 5_000_000, timeout: float = 15, max_redirects: int = 5,
               transport: httpx.BaseTransport | None = None) -> httpx.Response:
    """GET with the SSRF guard applied to every hop. The connection is pinned to the validated IP
    (Host header + SNI preserved) so DNS rebinding between check and connect is not possible."""
    headers_base = {"User-Agent": "Elestash/0.6 (+link-preview)"}
    with httpx.Client(follow_redirects=False, timeout=timeout, transport=transport) as c:
        for _ in range(max_redirects + 1):
            host, ips = check_url(url)
            p = urlsplit(url)
            headers = {**headers_base, "Host": p.netloc.rsplit("@", 1)[-1]}
            ext = {"sni_hostname": host} if p.scheme == "https" else {}
            err: Exception | None = None
            for ip in ips:  # IPv4 first; fall through to the next validated IP only if connecting fails
                netloc = f"[{ip}]" if ":" in ip else ip
                if p.port:
                    netloc += f":{p.port}"
                pinned = p._replace(netloc=netloc).geturl()
                try:
                    with c.stream("GET", pinned, headers=headers, extensions=ext) as r:
                        if r.is_redirect and r.headers.get("location"):
                            url = urljoin(url, r.headers["location"])
                            break
                        deadline = time.monotonic() + max(timeout * 2, 30.0)
                        buf = bytearray()
                        for chunk in r.iter_bytes(chunk_size=65536):
                            buf += chunk
                            if len(buf) > max_bytes:
                                raise SSRFError("response too large")
                            if time.monotonic() > deadline:  # slow-drip server: total transfer cap
                                raise httpx.ReadTimeout("total download deadline exceeded")
                        clean_headers = [(k, v) for k, v in r.headers.multi_items() if k.lower() not in ("content-encoding", "content-length")]
                        return httpx.Response(r.status_code, headers=clean_headers, content=bytes(buf), request=r.request)
                except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                    err = e
            else:
                raise err  # every IP failed to connect (ips is never empty: check_url rejects that)
    raise SSRFError("too many redirects")


def safe_endpoint_check(url: str):
    """Registration-time check for a push endpoint: https, port 443, public IPs only."""
    p = urlsplit(url)
    if p.scheme != "https" or p.port not in (None, 443):
        raise SSRFError("only https on port 443 is allowed")
    check_url(url)


def safe_post(url: str, content: bytes, headers: dict, *, timeout: float = 10, max_bytes: int = 65536,
              transport: httpx.BaseTransport | None = None) -> httpx.Response:
    """HTTPS-only POST with the SSRF guard: validated at call time, connection pinned to the validated IP (Host + SNI kept),
    no redirects followed, short timeout, tiny response cap. Used for Web Push endpoints."""
    safe_endpoint_check(url)
    p = urlsplit(url)
    host, ips = check_url(url)
    err: Exception | None = None
    with httpx.Client(follow_redirects=False, timeout=timeout, transport=transport) as c:
        for ip in ips:
            pinned = p._replace(netloc=f"[{ip}]" if ":" in ip else ip).geturl()
            try:
                with c.stream("POST", pinned, content=content, headers={**headers, "Host": p.netloc}, extensions={"sni_hostname": host}) as r:
                    buf = bytearray()
                    it = r.iter_bytes()
                    while len(buf) < max_bytes:  # max_bytes=0 reads nothing
                        chunk = next(it, None)
                        if chunk is None:
                            break
                        buf += chunk[:max_bytes - len(buf)]
                    body = bytes(buf)
                    return httpx.Response(r.status_code, headers=r.headers, content=body, request=r.request)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                err = e
    raise err


# ---------- uploads ----------
# ext -> (kind, allowed declared MIME majors, canonical mime)
UPLOAD_TYPES = {
    **{e: ("image", ("image",), f"image/{m}") for e, m in
       [("jpg", "jpeg"), ("jpeg", "jpeg"), ("png", "png"), ("gif", "gif"), ("webp", "webp"), ("heic", "heic"), ("heif", "heif")]},
    **{e: ("voice", ("audio",), m) for e, m in
       [("mp3", "audio/mpeg"), ("m4a", "audio/mp4"), ("wav", "audio/wav"), ("ogg", "audio/ogg"), ("oga", "audio/ogg"),
        ("opus", "audio/ogg"), ("aac", "audio/aac"), ("flac", "audio/flac")]},
    **{e: ("video", ("video",), m) for e, m in
       [("mp4", "video/mp4"), ("mov", "video/quicktime"), ("mkv", "video/x-matroska"), ("m4v", "video/mp4")]},
    "webm": ("video", ("video", "audio"), "video/webm"),
    "pdf": ("file", ("application",), "application/pdf"),
    "txt": ("file", ("text",), "text/plain"),
    "md": ("file", ("text",), "text/plain"),
    "csv": ("file", ("text",), "text/csv"),
    "json": ("file", ("application", "text"), "application/json"),
}


class UploadError(ValueError):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


@dataclass
class ValidUpload:
    original_name: str
    stored_id: str
    ext: str
    kind: str
    mime: str

    @property
    def stored_name(self):
        return f"{self.stored_id}.{self.ext}"


def sanitize_filename(name: str) -> str:
    name = (name or "file").replace("\\", "/").split("/")[-1].replace("\x00", "")
    name = re.sub(r"[^\w.\- ]", "_", name).strip(". ") or "file"
    return name[:120]


def validate_upload(filename: str, content_type: str | None) -> ValidUpload:
    safe = sanitize_filename(filename)
    ext = os.path.splitext(safe)[1].lstrip(".").lower()
    if ext not in UPLOAD_TYPES:
        raise UploadError(f"file type .{ext or '?'} not allowed", 415)
    kind, majors, mime = UPLOAD_TYPES[ext]
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct and ct != "application/octet-stream" and ct.split("/")[0] not in majors:
        raise UploadError(f"content type {ct} does not match .{ext}", 415)
    return ValidUpload(safe, uuid.uuid4().hex, ext, kind, mime)


def save_upload(dest_dir, up: ValidUpload, fileobj, max_bytes: int) -> int:
    """Stream to disk under a UUID name; abort and delete if over the cap."""
    path = dest_dir / up.stored_name
    size = 0
    try:
        with open(path, "wb") as out:
            while chunk := fileobj.read(1 << 20):
                size += len(chunk)
                if size > max_bytes:
                    raise UploadError("file too large", 413)
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return size
