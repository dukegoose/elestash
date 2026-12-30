"""Plan D: image text search (Tesseract) and PDF first-page previews."""
import asyncio
import io
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

from backend import media, worker
from backend.db import Repo
from backend.main import create_app
from backend.media import ocr_image, render_pdf_preview
from backend.worker import Worker, process_asset, process_item
from tests.conftest import PW, FakeEmbedder, FakeTranscriber, make_settings

from .test_multiuser import add_user

TESS = shutil.which("tesseract")


def png(size=(40, 30), fmt="PNG", **kw):
    b = io.BytesIO()
    Image.new("RGB", size, "white").save(b, fmt, **kw)
    return b.getvalue()


def pdf(w=200, h=300, password=None):
    wr = PdfWriter()
    wr.add_blank_page(w, h)
    if password:
        wr.encrypt(password)
    b = io.BytesIO()
    wr.write(b)
    return b.getvalue()


def upload(c, name, data, mime, **q):
    r = c.post("/api/v1/capture?sync=true" + "".join(f"&{k}={v}" for k, v in q.items()), files={"file": (name, data, mime)})
    assert r.status_code == 201, r.text
    return r.json()


def up_png(c, data=None, **q):
    it = upload(c, "shot.png", data or png(), "image/png", **q)
    return it["id"], it["assets"][0]["id"]


def up_pdf(c, data=None):
    it = upload(c, "doc.pdf", data or pdf(), "application/pdf")
    return it["id"], it["assets"][0]["id"]


@pytest.fixture
def ocr(state, monkeypatch):
    """Pretend Tesseract is installed; recognized text comes from `ocr.text`."""
    state.ocr_ready = True
    calls = []

    class F:
        text = "invoice 4711 zebra"

    def fake(path, langs="eng", **kw):
        calls.append(path)
        return media.OcrResult("done", F.text)
    monkeypatch.setattr(media, "ocr_image", fake)
    F.calls = calls
    return F


def previews(state):
    return sorted(p.name for p in state.settings.preview_dir.iterdir())


# ---------- ocr_image ----------
@pytest.fixture
def fake_tess(monkeypatch):
    seen = {}
    monkeypatch.setattr(media.shutil, "which", lambda n: "/usr/bin/tesseract")

    def run(cmd, **kw):
        assert isinstance(cmd, list) and not kw.get("shell") and kw["timeout"]
        with Image.open(cmd[1]) as im:
            seen["size"], seen["cmd"] = im.size, cmd
        if "raise" in seen:
            raise seen["raise"]
        return subprocess.CompletedProcess(cmd, 0, seen.get("out", "hello world\n"), "")
    monkeypatch.setattr(media.subprocess, "run", run)
    return seen


def test_ocr_text_and_cap(tmp_path, fake_tess):
    f = tmp_path / "a.png"
    f.write_bytes(png())
    r = ocr_image(f, "eng+deu", max_chars=5)
    assert (r.status, r.text) == ("done", "hello") and fake_tess["cmd"][-2:] == ["-l", "eng+deu"]


def test_ocr_blank_is_done_without_error(tmp_path, fake_tess):
    fake_tess["out"] = "\n \n"
    f = tmp_path / "a.png"
    f.write_bytes(png())
    assert ocr_image(f) == media.OcrResult("done", "", "")


def test_ocr_supported_formats_and_unsupported(tmp_path, fake_tess):
    for fmt in ("JPEG", "PNG", "WEBP"):
        (tmp_path / "x").write_bytes(png(fmt=fmt))
        assert ocr_image(tmp_path / "x").status == "done", fmt
    (tmp_path / "g").write_bytes(png(fmt="GIF"))
    assert ocr_image(tmp_path / "g").status == "failed"
    (tmp_path / "t").write_text("not an image")
    assert ocr_image(tmp_path / "t").status == "failed"


def test_ocr_corrupt_truncated(tmp_path, fake_tess):
    (tmp_path / "x").write_bytes(png((300, 300), "PNG")[:200])
    r = ocr_image(tmp_path / "x")
    assert r.status == "failed" and r.error


def test_ocr_pixel_limit_checked_before_decode(tmp_path, fake_tess, monkeypatch):
    (tmp_path / "x").write_bytes(png((100, 100)))
    r = ocr_image(tmp_path / "x", max_pixels=5000)
    assert r.status == "failed" and "too large" in r.error and "cmd" not in fake_tess
    monkeypatch.setattr(Image.Image, "load", lambda self: (_ for _ in ()).throw(AssertionError("decoded")))
    assert ocr_image(tmp_path / "x", max_pixels=5000).status == "failed"


def test_ocr_downscales_and_rotates(tmp_path, fake_tess):
    (tmp_path / "big").write_bytes(png((1000, 400)))
    ocr_image(tmp_path / "big", max_dim=500)
    assert fake_tess["size"] == (500, 200)
    im = Image.new("RGB", (60, 20), "white")
    ex = Image.Exif()
    ex[0x0112] = 6  # rotate 90 on display
    im.save(tmp_path / "rot.jpg", exif=ex)
    ocr_image(tmp_path / "rot.jpg")
    assert fake_tess["size"] == (20, 60)


def test_ocr_animated_uses_first_frame(tmp_path, fake_tess):
    a = Image.new("RGB", (30, 20), "red")
    b = Image.new("RGB", (30, 20), "blue")
    a.save(tmp_path / "a.webp", save_all=True, append_images=[b], duration=50)
    assert ocr_image(tmp_path / "a.webp").status == "done" and fake_tess["size"] == (30, 20)


def test_ocr_timeout_and_missing_tesseract(tmp_path, fake_tess, monkeypatch):
    (tmp_path / "x").write_bytes(png())
    fake_tess["raise"] = subprocess.TimeoutExpired("tesseract", 30)
    r = ocr_image(tmp_path / "x")
    assert r.status == "failed" and "timed out" in r.error
    monkeypatch.setattr(media.shutil, "which", lambda n: None)
    assert ocr_image(tmp_path / "x").status == "unavailable"


@pytest.mark.skipif(not TESS, reason="tesseract not installed")
def test_real_tesseract_reads_text_and_blank(tmp_path):
    im = Image.new("RGB", (600, 120), "white")
    ImageDraw.Draw(im).text((20, 30), "ZEBRA 4711", fill="black", font=ImageFont.load_default(size=56))
    im.save(tmp_path / "t.png")
    r = ocr_image(tmp_path / "t.png")
    assert r.status == "done" and "ZEBRA" in r.text.upper()
    im.rotate(0).save(tmp_path / "t.webp")
    assert "ZEBRA" in ocr_image(tmp_path / "t.webp").text.upper()
    Image.new("RGB", (200, 100), "white").save(tmp_path / "b.png")
    assert ocr_image(tmp_path / "b.png") == media.OcrResult("done", "", "")


# ---------- startup checks ----------
def test_missing_tesseract_keeps_app_running(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(media.shutil, "which", lambda n: None)
    app = create_app(make_settings(tmp_path), embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert app.state.cap.ocr_ready is False and "tesseract" in caplog.text
    app.state.cap.repo.close()


def test_unavailable_language_fails_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(media.shutil, "which", lambda n: "/usr/bin/tesseract")
    monkeypatch.setattr(media.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "List of available languages (2):\neng\nosd\n", ""))
    with pytest.raises(ValueError, match="deu"):
        create_app(make_settings(tmp_path, ocr_langs="eng+deu"), embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert media.check_ocr("eng,osd") is True


def test_ocr_disabled_skips_tesseract_check(tmp_path, monkeypatch):
    monkeypatch.setattr(media.shutil, "which", lambda n: pytest.fail("checked"))
    app = create_app(make_settings(tmp_path, ocr=False), embedder=FakeEmbedder(), transcriber=FakeTranscriber())
    assert app.state.cap.ocr_ready is False
    app.state.cap.repo.close()


# ---------- PDF previews (real pypdfium2) ----------
def test_render_pdf_preview(tmp_path):
    (tmp_path / "a.pdf").write_bytes(pdf(612, 792))
    out = tmp_path / "o.jpg"
    assert render_pdf_preview(tmp_path / "a.pdf", out) is None
    with Image.open(out) as im:
        assert im.format == "JPEG" and im.height <= 900 and im.width <= 600
    (tmp_path / "wide.pdf").write_bytes(pdf(3000, 100))
    assert render_pdf_preview(tmp_path / "wide.pdf", tmp_path / "w.jpg") is None
    assert Image.open(tmp_path / "w.jpg").width == 600
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf", "o.jpg", "w.jpg", "wide.pdf"]


@pytest.mark.parametrize("name,data", [("enc", pdf(password="pw")), ("corrupt", b"%PDF-1.4\ngarbage"), ("empty", b""), ("huge", pdf(60000, 60000))])
def test_render_pdf_failures_leave_nothing(tmp_path, name, data):
    (tmp_path / "in.pdf").write_bytes(data)
    err = render_pdf_preview(tmp_path / "in.pdf", tmp_path / "o.jpg")
    assert err and sorted(p.name for p in tmp_path.iterdir()) == ["in.pdf"]


def test_render_pdf_timeout(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(media.subprocess, "run", boom)
    assert "timed out" in render_pdf_preview(tmp_path / "a.pdf", tmp_path / "o.jpg")


# ---------- API: OCR text ----------
def test_ocr_text_is_searchable_and_not_duplicated(client, state, ocr):
    iid, aid = up_png(client)
    assert client.get("/api/v1/items", params={"q": "zebra"}).json()["items"] == []
    before = state.repo.get_item(1, iid)
    process_asset(state, aid)
    it = client.get(f"/api/v1/items/{iid}").json()
    assert it["content"] == "invoice 4711 zebra" and it["assets"][0]["ocr_text"] == "invoice 4711 zebra" and it["assets"][0]["ocr_status"] == "done"
    assert it["title"] == before["title"] and it["body"] == before["body"] and it["updated_at"] == before["updated_at"]
    assert [i["id"] for i in client.get("/api/v1/items", params={"q": "zebra"}).json()["items"]] == [iid]
    process_asset(state, aid)  # finished: not redone
    process_item(state, iid)
    process_item(state, iid)
    assert state.repo.get_item(1, iid)["content"] == "invoice 4711 zebra" and len(ocr.calls) == 1


def test_ocr_keeps_other_content_and_local_only(client, state, ocr):
    iid, aid = up_png(client)
    state.repo.update_item(1, iid, body="my note", local_only=True)
    state.repo.set_content_quiet(iid, "link text")
    process_asset(state, aid)
    it = state.repo.get_item(1, iid)
    assert it["content"] == "link text\n\ninvoice 4711 zebra" and it["body"] == "my note" and it["local_only"] is True


def test_item_response_hides_paths(client, state):
    iid, aid = up_pdf(client)
    process_asset(state, aid)
    a = client.get(f"/api/v1/items/{iid}").json()["assets"][0]
    assert a["has_preview"] and a["preview_url"] == f"/api/v1/media/{aid}/preview"
    assert "preview_filename" not in a and str(state.settings.data_dir) not in str(a) and ".jpg" not in str(a)
    assert "preview_filename" not in str(client.get("/api/v1/items").json())


def test_failed_ocr_recorded_once(client, state, monkeypatch):
    state.ocr_ready = True
    n = []
    monkeypatch.setattr(media, "ocr_image", lambda *a, **k: n.append(1) or media.OcrResult("failed", "", "boom"))
    iid, aid = up_png(client)
    process_asset(state, aid)
    process_asset(state, aid)
    assert len(n) == 1 and state.repo.asset_proc(aid)["ocr_error"] == "boom"
    assert state.repo.get_item(1, iid)["processing_status"] == "ready"  # the item stays usable


# ---------- API: previews ----------
def test_preview_route_and_cross_user(client, app, state):
    bob, _ = add_user(client, app)
    iid, aid = up_pdf(client)
    assert client.get(f"/api/v1/media/{aid}/preview").status_code == 404  # not rendered yet
    process_asset(state, aid)
    r = client.get(f"/api/v1/media/{aid}/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    assert bob.get(f"/api/v1/media/{aid}/preview").status_code == 404
    assert TestClient(app).get(f"/api/v1/media/{aid}/preview").status_code == 401


def test_bad_pdf_keeps_file_row(client, state):
    iid, aid = up_pdf(client, b"%PDF-1.4 broken")
    process_asset(state, aid)
    a = client.get(f"/api/v1/items/{iid}").json()["assets"][0]
    assert a["has_preview"] is False and state.repo.asset_proc(aid)["preview_status"] == "failed" and previews(state) == []


def test_trash_keeps_preview_restore_resumes_permanent_delete_removes(client, state):
    iid, aid = up_pdf(client)
    iid2, aid2 = up_pdf(client)
    process_asset(state, aid)
    client.delete(f"/api/v1/items/{iid}")
    client.delete(f"/api/v1/items/{iid2}")
    assert previews(state) == [f"{aid}.jpg"]
    process_asset(state, aid2)  # in Trash: skipped
    assert previews(state) == [f"{aid}.jpg"] and state.repo.assets_needing_work() == []
    client.post(f"/api/v1/items/{iid2}/restore")
    assert state.repo.assets_needing_work() == [aid2]
    assert client.delete(f"/api/v1/items/{iid}/permanent").status_code == 200
    assert previews(state) == []


def test_user_delete_removes_previews(client, app, state):
    _, bid = add_user(client, app)
    bob = TestClient(app)
    bob.post("/api/v1/auth/login", json={"username": "bob", "password": PW})
    _, aid = up_pdf(bob)
    process_asset(state, aid)
    assert previews(state) == [f"{aid}.jpg"]
    assert client.delete(f"/api/v1/users/{bid}").status_code in (200, 204)
    assert previews(state) == []


def test_delete_during_rendering_discards_result(client, state, monkeypatch):
    iid, aid = up_pdf(client)
    real = media.render_pdf_preview

    def slow(pdf_path, out):
        err = real(pdf_path, out)
        state.hard_delete(1, [iid])  # user deletes the item while the renderer was running
        return err
    monkeypatch.setattr(media, "render_pdf_preview", slow)
    process_asset(state, aid)
    assert previews(state) == [] and state.repo.asset_proc(aid) == {}


def test_delete_during_ocr_discards_result(client, state, ocr, monkeypatch):
    iid, aid = up_png(client)
    monkeypatch.setattr(media, "ocr_image", lambda *a, **k: (state.hard_delete(1, [iid]), media.OcrResult("done", "late"))[1])
    process_asset(state, aid)
    assert state.repo.asset_proc(aid) == {}


# ---------- opt-outs ----------
def test_server_opt_outs(client, state, ocr):
    iid, aid = up_png(client)
    _, pid = up_pdf(client)
    state.settings.ocr = False
    process_asset(state, aid)
    assert ocr.calls == [] and state.repo.asset_proc(aid) == {}
    state.settings.pdf_previews = False
    process_asset(state, pid)
    assert previews(state) == []
    state.settings.ocr = True
    process_asset(state, aid)  # turning it on later picks the work up
    assert len(ocr.calls) == 1


def test_preview_only_when_ocr_unavailable(client, state):
    state.ocr_ready = False
    _, aid = up_png(client)
    _, pid = up_pdf(client)
    process_asset(state, aid)
    process_asset(state, pid)
    assert state.repo.asset_proc(aid) == {} and previews(state) == [f"{pid}.jpg"]


def test_user_opt_out_and_reenable(client, state, ocr):
    assert client.get("/api/v1/settings").json()["ocr_enabled"] is True
    iid, aid = up_png(client)
    assert client.put("/api/v1/settings", json={"ocr_enabled": False}).json()["ocr_enabled"] is False
    process_asset(state, aid)
    assert ocr.calls == [] and state.repo.assets_needing_work() == [aid]
    client.put("/api/v1/settings", json={"ocr_enabled": True})
    process_asset(state, aid)
    assert len(ocr.calls) == 1
    client.put("/api/v1/settings", json={"ocr_enabled": False})  # recognized text stays searchable
    assert [i["id"] for i in client.get("/api/v1/items", params={"q": "zebra"}).json()["items"]] == [iid]


# ---------- backfill ----------
def run_worker(state, wait=5):
    async def go():
        w = Worker(state)
        state.worker = w
        await w.start()
        t = time.time()
        while (w.media_pending or not w.media_q.empty()) and time.time() - t < wait:
            await asyncio.sleep(0.05)
        await w.stop()
        state.worker = None
    asyncio.run(go())


def test_backfill_newest_first_preserves_content_and_skips(client, state, ocr, monkeypatch):
    fetched = []
    monkeypatch.setattr(media, "link_preview", lambda u: fetched.append(u))
    monkeypatch.setattr(state.transcriber, "transcribe", lambda p: fetched.append(p))
    old, a_old = up_png(client)
    new, a_new = up_png(client)
    trashed, a_tr = up_png(client)
    done, a_done = up_png(client)
    expired, a_exp = up_png(client)
    client.delete(f"/api/v1/items/{trashed}")
    state.repo.set_proc(a_done, ocr_status="done", ocr_text="")
    state.repo.x("UPDATE items SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", expired)
    state.repo.update_item(1, old, archived=True)
    snap = {i: state.repo.q1("SELECT title,body,updated_at FROM items WHERE id=?", i) for i in (old, new)}
    order = []
    ocr.calls.clear()
    monkeypatch.setattr(media, "ocr_image", lambda p, langs="eng", **k: order.append(Path(p).name) or media.OcrResult("done", "word " + Path(p).stem[:4]))
    names = {a: state.repo.q1("SELECT stored_name FROM assets WHERE id=?", a)["stored_name"] for a in (a_old, a_new, a_tr, a_done, a_exp)}
    assert state.repo.assets_needing_work() == [a_new, a_old]  # newest first, archived included
    run_worker(state)
    assert order == [names[a_new], names[a_old]]
    for i in (old, new):
        assert {k: state.repo.q1("SELECT title,body,updated_at FROM items WHERE id=?", i)[k] for k in ("title", "body", "updated_at")} == snap[i]
        assert state.repo.q1("SELECT content FROM items WHERE id=?", i)["content"].startswith("word ")
    assert fetched == []
    assert [i["id"] for i in client.get("/api/v1/items", params={"q": "word"}).json()["items"]] == [new]  # archived hidden by default
    order.clear()
    run_worker(state)  # restart: nothing left to do
    assert order == []


def test_backfill_disabled_by_setting(client, state, ocr):
    up_png(client)
    state.settings.ocr_backfill = False
    run_worker(state)
    assert ocr.calls == []


def test_new_upload_goes_ahead_of_backfill(state):
    async def go():
        w = Worker(state)
        w.media_q = asyncio.PriorityQueue()
        w._put_assets(["old1", "old2"], 1)
        w._put_assets(["fresh"], 0)
        return [(await w.media_q.get())[2] for _ in range(3)]
    assert asyncio.run(go()) == ["fresh", "old1", "old2"]


def test_process_item_queues_assets(client, state, ocr):
    queued = []
    iid, aid = up_png(client)
    state.worker = type("W", (), {"submit_asset": lambda self, a: queued.append(a)})()
    process_item(state, iid)
    process_item(state, iid, embed_only=True)
    assert queued == [aid]
    state.worker = None


# ---------- migration ----------
def test_migration_13_to_14_and_fresh(tmp_path):
    p = tmp_path / "v13.db"
    r = Repo(p)
    cols = [c[1] for c in r.conn.execute("PRAGMA table_info(asset_processing)")]
    assert cols == ["asset_id", "ocr_status", "ocr_text", "ocr_error", "preview_status", "preview_filename", "preview_error", "updated_at"]
    uid = r.create_user("u", "h")
    iid = r.create_item(uid, title="keep")
    r.add_asset(uid, iid, "a" * 32, "s.png", "s.png", "image/png", 1, "image")
    r.set_proc("a" * 32, ocr_status="done")
    r.conn.execute("DROP TABLE asset_processing")
    r.conn.execute("PRAGMA user_version=13")
    r.conn.commit()
    r.close()
    r = Repo(p)
    assert list(tmp_path.glob("v13.db.pre-v14-*.bak"))
    assert r.get_item(uid, iid)["title"] == "keep" and r.q1("PRAGMA user_version")["user_version"] == 15
    assert r.set_proc("a" * 32, ocr_status="done") and not r.set_proc("b" * 32, ocr_status="done")
    r.x("DELETE FROM items WHERE id=?", iid)  # cascade
    assert r.q("SELECT * FROM asset_processing") == []
