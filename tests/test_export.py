"""Full library export: archive contents, privacy, session-only access, cleanup, limits."""
import io
import json
import shutil
import zipfile

from fastapi.testclient import TestClient

from backend.main import create_app
from .conftest import PW, FakeEmbedder, FakeTranscriber, bearer, make_settings
from .test_multiuser import add_user


def export(c, **kw):
    return c.post("/api/v1/export", json={"password": PW, **kw})


def fetch(c, **kw):
    r = export(c, **kw)
    assert r.status_code == 200, r.text
    d = c.get(r.json()["download_url"])
    assert d.status_code == 200
    return zipfile.ZipFile(io.BytesIO(d.content)), r.json(), d


def lib(z):
    return json.loads(z.read("library.json"))


def test_structure_and_flags(client, cap, state):
    cap("plain note")
    a = cap("archived one")
    state.repo.x("UPDATE items SET archived=1 WHERE id=?", a["id"])
    lo = cap("secret local", local_only=True)
    exp = cap("expiring", expires_at="2099-01-01")
    f = client.post("/api/v1/capture?sync=true", files={"file": ("pic.png", b"\x89PNGdata", "image/png")}).json()
    z, resp, d = fetch(client)
    names = z.namelist()
    assert {"library.json", "README.txt"} <= set(names)
    assert any(n.startswith("notes/") and n.endswith(".md") for n in names)
    assert any(n.startswith("media/") and n.endswith("pic.png") for n in names)
    assert resp["missing_files"] == []
    assert "attachment" in d.headers["content-disposition"] and "no-store" in d.headers["cache-control"]
    L = lib(z)
    assert L["format_version"] == 1 and L["username"] == "admin" and L["include_trash"] is False
    byid = {i["id"]: i for i in L["items"]}
    assert byid[a["id"]]["archived"] is True and lo["id"] in byid
    assert byid[exp["id"]]["expires_at"] == exp["expires_at"] != None
    note = z.read(next(n for n in names if n.startswith(f"notes/{f['id']}-"))).decode()
    assert "../media/" in note
    assert z.getinfo(next(n for n in names if n.endswith("pic.png"))).compress_type == zipfile.ZIP_STORED
    assert z.getinfo("library.json").compress_type == zipfile.ZIP_DEFLATED


def test_trash(client, cap):
    t = cap("trashed")
    cap("kept")
    client.delete(f"/api/v1/items/{t['id']}")
    assert t["id"] not in {i["id"] for i in lib(fetch(client)[0])["items"]}
    L = lib(fetch(client, include_trash=True)[0])
    assert t["id"] in {i["id"] for i in L["items"]} and L["include_trash"] is True


def test_no_secrets_or_other_users(client, app, cap):
    cap("admin note")
    bob, _ = add_user(client, app)
    bob.post("/api/v1/capture?sync=true", json={"text": "BOBPRIVATE"})
    client.post("/api/v1/auth/tokens", json={"name": "tk", "scopes": ["read"]})
    z, _, _ = fetch(client)
    blob = b"".join(z.read(n) for n in z.namelist()).decode(errors="ignore")
    assert "BOBPRIVATE" not in blob and "bob" not in blob.lower().replace("bob_", "")
    for bad in ("password_hash", "argon", "$2b$", "token_hash", "embedding", "bot_token"):
        assert bad not in blob
    z2, _, _ = fetch(bob)
    assert "admin note" not in b"".join(z2.read(n) for n in z2.namelist()).decode(errors="ignore")


def test_missing_media_recorded(client, state):
    f = client.post("/api/v1/capture?sync=true", files={"file": ("a.pdf", b"%PDF", "application/pdf")}).json()
    for p in state.settings.upload_dir.iterdir():
        p.unlink()
    z, resp, _ = fetch(client)
    assert len(resp["missing_files"]) == 1 and resp["missing_files"][0]["filename"] == "a.pdf"
    assert lib(z)["missing_files"] == resp["missing_files"]
    assert not any(n.startswith("media/") for n in z.namelist())
    assert f["id"]


def test_unsafe_filenames(client):
    client.post("/api/v1/capture?sync=true", files={"file": ("../../etc/pa\x01ss\\wd.txt", b"x", "text/plain")})
    client.post("/api/v1/capture?sync=true", json={"text": "t", "title": "../../evil\nname"})
    z, _, _ = fetch(client)
    for n in z.namelist():
        assert ".." not in n and "\\" not in n and not n.startswith("/") and all(ord(ch) >= 32 for ch in n)
    assert any(n.startswith("media/") and n.endswith("wd.txt") for n in z.namelist())


def test_session_only_and_password(client, anon, make_token):
    tok, _ = make_token("admin")
    assert client.post("/api/v1/export", json={"password": PW}, headers=bearer(tok)).status_code in (401, 403)
    assert TestClient(client.app).post("/api/v1/export", json={"password": PW}).status_code == 401
    assert client.post("/api/v1/export", json={"password": "wrong"}).status_code == 403
    r = export(client).json()
    assert client.get(r["download_url"], headers=bearer(tok)).status_code in (401, 403)


def test_cross_user_and_single_use(client, app):
    bob, _ = add_user(client, app)
    r = export(client).json()
    assert bob.get(r["download_url"]).status_code == 404
    assert client.get(r["download_url"]).status_code == 200
    assert client.get(r["download_url"]).status_code == 404  # single use


def test_cleanup_after_download_and_startup(client, state, tmp_path):
    d = state.settings.data_dir / "exports"
    assert (d.stat().st_mode & 0o777) == 0o700
    r = export(client).json()
    assert len(list(d.iterdir())) == 1
    client.get(r["download_url"])
    assert list(d.iterdir()) == []
    export(client)
    assert len(list(d.iterdir())) == 1
    create_app(make_settings(tmp_path), embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert list(d.iterdir()) == []


def test_limits(client, app, state, monkeypatch):
    bob, _ = add_user(client, app)
    state.export_active.add(1)
    assert export(client).status_code == 409
    state.export_active.update({1, 98})
    assert export(bob).status_code == 429
    state.export_active.clear()
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 10, 0))
    assert export(client).status_code == 507
