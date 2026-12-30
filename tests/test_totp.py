"""Two-factor sign-in (TOTP + recovery codes)."""
import base64
import os
import sqlite3
import subprocess
import sys
import threading
import time

from fastapi.testclient import TestClient

from backend import db, totp
from backend.reset_totp import main as reset_main

from .conftest import PW, bearer, make_settings
from .test_multiuser import add_user

A = "/api/v1/auth/"


def enable(c, state, uid):
    """Set up + confirm two-factor for the signed-in client; returns (secret, recovery_codes)."""
    r = c.post(A + "totp/setup", json={"password": PW})
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = c.post(A + "totp/confirm", json={"code": totp.code_at(secret, int(time.time() // 30))})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def next_code(secret, state, uid):
    """A valid code for a step newer than the last one accepted (tests move forward without sleeping)."""
    last = state.repo.totp_row(uid)["last_step"] or 0
    return totp.code_at(secret, max(last + 1, int(time.time() // 30)))


def first_factor(app, name="admin"):
    c = TestClient(app)
    r = c.post(A + "login", json={"username": name, "password": PW})
    assert r.status_code == 200
    return c, r.json()


def test_rfc6238_vectors():
    secret = base64.b32encode(b"12345678901234567890").decode()
    for t, want in ((59, "94287082"), (1111111109, "07081804"), (1234567890, "89005924"), (2000000000, "69279037")):
        assert totp.code_at(secret, t // 30)[-6:] == want[-6:]
    assert totp.match_step(secret, "287082", now=59) == 1


def test_window_is_one_step(state):
    s = totp.new_secret()
    now = 1_000_000_000
    step = now // 30
    for d, ok in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
        assert (totp.match_step(s, totp.code_at(s, step + d), now) is not None) is ok, d


def test_setup_confirm_and_encrypted_at_rest(client, state):
    uid = client.get(A + "me").json()["id"]
    assert client.get(A + "me").json()["totp_enabled"] is False
    assert client.post(A + "totp/setup", json={"password": "wrong"}).status_code == 403
    r = client.post(A + "totp/setup", json={"password": PW}).json()
    assert r["otpauth_url"].startswith("otpauth://totp/Elestash:admin?secret=" + r["secret"]) and "issuer=Elestash" in r["otpauth_url"]
    assert len(base64.b32decode(r["secret"])) == 20
    raw = state.repo.q1("SELECT * FROM user_totp")
    assert r["secret"] not in raw["secret_enc"] and raw["enabled"] == 0
    assert r["secret"] not in open(state.settings.db_path, "rb").read().decode("latin1")
    assert client.get(A + "me").json()["totp_enabled"] is False
    assert client.post(A + "totp/confirm", json={"code": "000000"}).status_code == 403
    cur = totp.code_at(r["secret"], int(time.time() // 30))
    out = client.post(A + "totp/confirm", json={"code": cur}).json()
    assert out["enabled"] is True and len(set(out["recovery_codes"])) == 8
    assert all(len(c) == 9 and c[4] == "-" for c in out["recovery_codes"])
    assert client.get(A + "me").json()["totp_enabled"] is True
    assert state.repo.q1("SELECT COUNT(*) n FROM totp_recovery")["n"] == 8
    assert out["recovery_codes"][0].replace("-", "") not in str(state.repo.q("SELECT code_hash FROM totp_recovery"))
    assert client.post(A + "totp/setup", json={"password": PW}).status_code == 409
    assert client.get("/api/v1/users").json()["users"][0]["totp_enabled"] is True


def test_confirm_expired_and_wrong_step(client, state):
    uid = client.get(A + "me").json()["id"]
    s = client.post(A + "totp/setup", json={"password": PW}).json()["secret"]
    far = totp.code_at(s, int(time.time() // 30) + 5)
    assert client.post(A + "totp/confirm", json={"code": far}).status_code == 403
    state.repo.x("UPDATE user_totp SET pending_expires_at='2000-01-01T00:00:00+00:00' WHERE user_id=?", uid)
    assert client.post(A + "totp/confirm", json={"code": totp.code_at(s, int(time.time() // 30))}).status_code == 409
    adjacent = totp.code_at(s, int(time.time() // 30) - 1)
    client.post(A + "totp/setup", json={"password": PW})  # new pending secret replaces the expired one
    assert client.post(A + "totp/confirm", json={"code": adjacent}).status_code == 403  # old secret's code


def test_confirm_signs_out_other_sessions_only(client, app, state):
    other, _ = first_factor(app)
    assert other.get(A + "me").status_code == 200
    uid = client.get(A + "me").json()["id"]
    enable(client, state, uid)
    assert other.get(A + "me").status_code == 401
    assert client.get(A + "me").status_code == 200


def test_login_requires_second_step(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, codes = enable(client, state, uid)
    c = TestClient(app)
    r = c.post(A + "login", json={"username": "admin", "password": PW}).json()
    assert r["totp_required"] is True and "id" not in r and not c.cookies
    assert c.get(A + "me").status_code == 401
    ch = r["challenge"]
    assert state.repo.q1("SELECT token_hash FROM login_challenges")["token_hash"] != ch  # only the hash is stored
    assert c.post(A + "login/totp", json={"challenge": ch, "code": "123456"}).status_code == 401
    code = next_code(secret, state, uid)
    ok = c.post(A + "login/totp", json={"challenge": ch, "code": code})
    assert ok.status_code == 200 and ok.json()["username"] == "admin"
    assert c.get(A + "me").status_code == 200
    assert c.post(A + "login/totp", json={"challenge": ch, "code": code}).status_code == 401  # single use


def test_totp_replay_rejected(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, _ = enable(client, state, uid)
    code = next_code(secret, state, uid)
    assert totp.verify_second_factor(state.repo, state.settings.secret_key, state.fernet, uid, code)
    assert not totp.verify_second_factor(state.repo, state.settings.secret_key, state.fernet, uid, code)
    # older step than the last accepted one is also refused
    assert not totp.verify_second_factor(state.repo, state.settings.secret_key, state.fernet, uid, totp.code_at(secret, int(time.time() // 30) - 1))


def test_concurrent_reuse_only_one_wins(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, _ = enable(client, state, uid)
    code = next_code(secret, state, uid)
    res = []
    ts = [threading.Thread(target=lambda: res.append(totp.verify_second_factor(state.repo, state.settings.secret_key, state.fernet, uid, code)))
          for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert res.count(True) == 1


def test_recovery_codes_single_use_and_regenerate(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, codes = enable(client, state, uid)
    def login(code):
        t = TestClient(app)
        ch = t.post(A + "login", json={"username": "admin", "password": PW}).json()["challenge"]
        return t.post(A + "login/totp", json={"challenge": ch, "code": code})
    assert login(codes[0].lower()).status_code == 200  # case / dash tolerant
    assert login(codes[0]).status_code == 401
    assert login(codes[1].replace("-", "")).status_code == 200
    body = {"password": PW, "code": codes[2]}
    assert client.post(A + "totp/recovery-codes", json={**body, "password": "bad"}).status_code == 403
    new = client.post(A + "totp/recovery-codes", json=body).json()["recovery_codes"]
    assert len(new) == 8 and not set(new) & set(codes)
    assert login(codes[3]).status_code == 401  # old codes are gone
    assert login(new[0]).status_code == 200
    assert client.post(A + "totp/recovery-codes", json={"password": PW, "code": new[0]}).status_code == 403  # already used


def test_challenge_expiry_and_attempt_cap(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, _ = enable(client, state, uid)
    ch = lambda: TestClient(app).post(A + "login", json={"username": "admin", "password": PW}).json()["challenge"]
    t = TestClient(app)
    old = ch()
    state.repo.x("UPDATE login_challenges SET expires_at='2000-01-01T00:00:00+00:00'")
    assert t.post(A + "login/totp", json={"challenge": old, "code": next_code(secret, state, uid)}).status_code == 401
    assert state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"] == 0
    state.limiter._f.clear()  # the cap under test is the challenge's, not the limiter's
    tok = ch()
    for _ in range(5):
        assert t.post(A + "login/totp", json={"challenge": tok, "code": "000000"}).status_code == 401
    assert state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"] == 0
    assert t.post(A + "login/totp", json={"challenge": tok, "code": next_code(secret, state, uid)}).status_code == 401


def test_second_step_rate_limited(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, _ = enable(client, state, uid)
    t = TestClient(app)
    for _ in range(5):  # a fresh challenge each time so the per-challenge cap is not what stops us
        ch = t.post(A + "login", json={"username": "admin", "password": PW}).json()["challenge"]
        assert t.post(A + "login/totp", json={"challenge": ch, "code": "000000"}).status_code == 401
    ch = t.post(A + "login", json={"username": "admin", "password": PW}).json()["challenge"]
    assert t.post(A + "login/totp", json={"challenge": ch, "code": next_code(secret, state, uid)}).status_code == 429


def test_challenges_invalidated_by_changes(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, codes = enable(client, state, uid)
    pw = [PW]
    ch = lambda: TestClient(app).post(A + "login", json={"username": "admin", "password": pw[0]}).json()["challenge"]
    n = lambda: state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"]
    ch()
    assert client.post(A + "password", json={"current_password": PW, "new_password": PW + "x"}).status_code == 200
    pw[0] = PW + "x"
    assert n() == 0
    ch()
    state.repo.set_disabled(uid, True)
    assert n() == 0
    state.repo.set_disabled(uid, False)


def test_disable(client, app, state):
    uid = client.get(A + "me").json()["id"]
    secret, codes = enable(client, state, uid)
    TestClient(app).post(A + "login", json={"username": "admin", "password": PW})
    assert state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"] == 1
    assert client.post(A + "totp/disable", json={"password": PW, "code": "000000"}).status_code == 403
    assert client.post(A + "totp/disable", json={"password": "bad", "code": codes[0]}).status_code == 403
    assert client.post(A + "totp/disable", json={"password": PW, "code": next_code(secret, state, uid)}).json() == {"enabled": False}
    assert client.get(A + "me").json()["totp_enabled"] is False
    assert state.repo.q1("SELECT COUNT(*) n FROM user_totp")["n"] == 0 and state.repo.q1("SELECT COUNT(*) n FROM totp_recovery")["n"] == 0
    assert state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"] == 0
    assert client.post(A + "totp/disable", json={"password": PW, "code": "000000"}).status_code == 409
    assert TestClient(app).post(A + "login", json={"username": "admin", "password": PW}).json().get("username") == "admin"


def test_export_requires_code(client, state):
    uid = client.get(A + "me").json()["id"]
    assert client.post("/api/v1/export", json={"password": PW}).status_code == 200
    secret, codes = enable(client, state, uid)
    assert client.post("/api/v1/export", json={"password": PW}).status_code == 403
    assert client.post("/api/v1/export", json={"password": PW, "totp_code": "000000"}).status_code == 403
    assert client.post("/api/v1/export", json={"password": PW, "totp_code": codes[0]}).status_code == 200
    assert client.post("/api/v1/export", json={"password": PW, "totp_code": codes[0]}).status_code == 403
    assert client.post("/api/v1/export", json={"password": PW, "totp_code": next_code(secret, state, uid)}).status_code == 200


def test_session_only(client, anon, make_token):
    tok, _ = make_token("admin")
    for path, body in (("totp/setup", {"password": PW}), ("totp/confirm", {"code": "123456"}),
                       ("totp/disable", {"password": PW, "code": "123456"}), ("totp/recovery-codes", {"password": PW, "code": "123456"})):
        assert client.post(A + path, json=body, headers=bearer(tok)).status_code == 403, path
        assert anon.post(A + path, json=body).status_code == 401, path
    assert client.post("/api/v1/users/1/reset-totp", headers=bearer(tok)).status_code == 403
    assert client.post(A + "totp/setup", json={"password": PW}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_setup_password_rate_limited(client):
    for _ in range(5):
        assert client.post(A + "totp/setup", json={"password": "bad"}).status_code == 403
    assert client.post(A + "totp/setup", json={"password": PW}).status_code == 429


def test_admin_reset(client, app, state):
    bob, bid = add_user(client, app)
    enable(bob, state, bid)
    bob2 = TestClient(app)
    ch = bob2.post(A + "login", json={"username": "bob", "password": PW}).json()["challenge"]
    assert client.post(f"/api/v1/users/{bid}/reset-totp").json()["totp_enabled"] is False
    assert bob.get(A + "me").status_code == 401
    assert state.repo.q1("SELECT COUNT(*) n FROM login_challenges")["n"] == 0
    assert bob2.post(A + "login/totp", json={"challenge": ch, "code": "123456"}).status_code == 401
    assert bob2.post(A + "login", json={"username": "bob", "password": PW}).json()["username"] == "bob"
    aid = client.get(A + "me").json()["id"]
    assert client.post(f"/api/v1/users/{aid}/reset-totp").status_code == 409
    assert client.post("/api/v1/users/9999/reset-totp").status_code == 404
    assert bob2.post(f"/api/v1/users/{bid}/reset-totp").status_code == 403


def test_local_cli(client, app, state, tmp_path):
    bob, bid = add_user(client, app)
    enable(bob, state, bid)
    assert reset_main(["nobody"], state.settings) == 1
    assert reset_main(["BOB"], state.settings) == 0
    assert bob.get(A + "me").status_code == 401
    assert state.repo.totp_row(bid) is None
    enable_again = TestClient(app)
    assert enable_again.post(A + "login", json={"username": "bob", "password": PW}).json()["username"] == "bob"
    enable(enable_again, state, bid)
    env = {**os.environ, "ELESTASH_DATA_DIR": str(state.settings.data_dir), "ELESTASH_SECRET_KEY": "x"}
    r = subprocess.run([sys.executable, "-m", "backend.reset_totp", "bob"], env=env, capture_output=True, text=True, cwd=os.getcwd())
    assert r.returncode == 0, r.stderr
    assert state.repo.totp_row(bid) is None


def test_migration(tmp_path):
    p = tmp_path / "x.db"
    assert db.SCHEMA_VERSION == 14
    r = db.Repo(p)
    tables = lambda r: {x["name"] for x in r.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"user_totp", "totp_recovery", "login_challenges"} <= tables(r)
    uid = r.create_user("old", "h")
    # simulate a schema-12 database
    for t in ("login_challenges", "totp_recovery", "user_totp"):
        r.conn.execute(f"DROP TABLE {t}")
    r.conn.execute("PRAGMA user_version=12")
    r.close()
    r = db.Repo(p)
    assert r.q1("PRAGMA user_version")["user_version"] == 14
    assert {"user_totp", "totp_recovery", "login_challenges"} <= tables(r)
    assert r.get_user(uid)["totp_enabled"] is False
    assert list(tmp_path.glob("x.db.pre-v13-*.bak"))
    r.close()
    r = db.Repo(p)  # idempotent
    assert r.q1("PRAGMA user_version")["user_version"] == 14 and r.get_user(uid)["username"] == "old"
    r.remove_user(uid)
    r.close()
