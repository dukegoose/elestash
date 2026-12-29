"""Web Push (#46): VAPID (RFC 8292) + aes128gcm payload encryption (RFC 8188 / 8291), using `cryptography` only."""
import base64
import json
import logging
import os
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import security

log = logging.getLogger("elestash.push")
RAW_POINT = (serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
MAX_SUBS = 10  # per user
PAYLOAD = json.dumps({"title": "Elestash", "body": "You have a reminder", "url": "/"}).encode()  # nothing private on the lock screen


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hkdf(key, salt, info, n):
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(key)


def encrypt_payload(data: bytes, ua_public: bytes, auth_secret: bytes, salt: bytes | None = None, eph=None) -> bytes:
    eph = eph or ec.generate_private_key(ec.SECP256R1())
    as_pub = eph.public_key().public_bytes(*RAW_POINT)
    shared = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    ikm = _hkdf(shared, auth_secret, b"WebPush: info\x00" + ua_public + as_pub, 32)
    salt = salt or os.urandom(16)
    cek, nonce = _hkdf(ikm, salt, b"Content-Encoding: aes128gcm\x00", 16), _hkdf(ikm, salt, b"Content-Encoding: nonce\x00", 12)
    record = AESGCM(cek).encrypt(nonce, data + b"\x02", None)  # single, last record
    return salt + (4096).to_bytes(4, "big") + bytes([len(as_pub)]) + as_pub + record


def _vapid_key(state):
    """Server-wide VAPID key, generated once; the private half is Fernet-encrypted like connector secrets."""
    v = state.repo.kv_get("vapid")
    if v and (raw := security.decrypt(state.fernet, v["private"])):
        return serialization.load_der_private_key(unb64u(raw), None)
    k = ec.generate_private_key(ec.SECP256R1())
    der = k.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    state.repo.kv_set("vapid", {"private": security.encrypt(state.fernet, b64u(der))})
    return k


def public_key(state) -> str:
    return b64u(_vapid_key(state).public_key().public_bytes(*RAW_POINT))


def vapid_header(state, endpoint: str) -> str:
    p = urlsplit(endpoint)
    key = _vapid_key(state)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    claims = b64u(json.dumps({"aud": f"{p.scheme}://{p.netloc}", "exp": int(time.time()) + 12 * 3600,
                              "sub": (os.environ.get("ELESTASH_VAPID_SUBJECT", "").strip() or "mailto:admin@example.com")}).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={head}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public_key(state)}"


def validate_subscription(endpoint: str, p256dh: str, auth: str):
    """Raises ValueError for anything that is not a public https push endpoint with well-formed keys."""
    if len(endpoint) > 1000 or len(p256dh) > 200 or len(auth) > 100:
        raise ValueError("subscription too large")
    try:
        security.safe_endpoint_check(endpoint)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64u(p256dh))
        if len(unb64u(auth)) != 16:
            raise ValueError("bad auth secret")
    except security.SSRFError as e:
        raise ValueError(str(e)) from e
    except Exception as e:
        raise ValueError("invalid push subscription") from e


def send_to_user(state, uid: int, transport=None) -> bool:
    """Notify every device of this user. True if at least one accepted. 404/410 remove the subscription."""
    ok = False
    for s in state.repo.list_push_subs(uid):
        try:
            body = encrypt_payload(PAYLOAD, unb64u(s["p256dh"]), unb64u(s["auth"]))
            r = security.safe_post(s["endpoint"], body, {
                "Authorization": vapid_header(state, s["endpoint"]), "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "high"}, transport=transport)
        except Exception as e:  # SSRF refusal, network error, bad key: skip this device
            log.warning("push delivery failed: %s", type(e).__name__)
            continue
        if r.status_code in (404, 410):
            state.repo.delete_push_sub(uid, s["id"])
        elif 200 <= r.status_code < 300:
            ok = True
    return ok
