"""Two-factor sign-in: RFC 6238 TOTP (6 digits, 30 s, HMAC-SHA1) and one-time recovery codes. Standard library only."""
import base64
import hashlib
import hmac
import re
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from . import security

PERIOD, DIGITS, WINDOW = 30, 6, 1
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
RECOVERY_COUNT = 8
PENDING_TTL = timedelta(minutes=15)


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()  # 20 bytes = 32 base32 chars, no padding


def code_at(secret_b32: str, step: int) -> str:
    key = base64.b32decode(secret_b32)
    h = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS:0{DIGITS}d}"


def match_step(secret_b32: str, code: str, now: float | None = None) -> int | None:
    """Step whose code equals `code` (this step or one either side), else None."""
    step = int((time.time() if now is None else now) // PERIOD)
    found = None
    for s in range(step - WINDOW, step + WINDOW + 1):  # no early exit: constant work
        if hmac.compare_digest(code_at(secret_b32, s), code):
            found = s
    return found


def otpauth_url(username: str, secret: str) -> str:
    return f"otpauth://totp/Elestash:{quote(username, safe='')}?secret={secret}&issuer=Elestash&digits={DIGITS}&period={PERIOD}"


def norm_recovery(code: str) -> str:
    return re.sub(r"[\s-]", "", code).upper()


def new_recovery_codes() -> list[str]:
    out = []
    for _ in range(RECOVERY_COUNT):
        c = "".join(secrets.choice(ALPHABET) for _ in range(8))
        out.append(f"{c[:4]}-{c[4:]}")
    return out


def recovery_hash(secret_key: str, code: str) -> str:
    return hmac.new(secret_key.encode(), b"elestash totp recovery:" + norm_recovery(code).encode(), hashlib.sha256).hexdigest()


def expires(ttl: timedelta) -> str:
    return (datetime.now(UTC) + ttl).isoformat(timespec="seconds")


def verify_second_factor(repo, secret_key: str, fernet, uid: int, code: str, now: float | None = None) -> bool:
    """A current TOTP code (each step usable once) or an unused recovery code (consumed). Needs two-factor enabled."""
    row = repo.totp_row(uid)
    if not row or not row["enabled"]:
        return False
    code = (code or "").strip().replace(" ", "")
    if re.fullmatch(r"\d{6}", code):
        step = match_step(security.decrypt(fernet, row["secret_enc"]), code, now)
        return step is not None and repo.totp_claim_step(uid, step)
    return bool(re.fullmatch(r"[A-Za-z0-9-]{8,12}", code)) and repo.consume_recovery(uid, recovery_hash(secret_key, code))
