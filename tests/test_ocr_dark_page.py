"""Dark-background page photos: detector, Tesseract settings with fallback, and the one-time refresh of finished OCR."""
import asyncio
import io
import random
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from backend import media, worker
from backend.worker import REFRESH_KEY, Worker, process_asset

from .test_image_search import TESS, run_worker, up_png

ING = [("1 cup", "Nutella spread"), ("1 stick", "salted butter"), ("1/4 cup", "granulated sugar"), ("2 large", "eggs at room temp"),
       ("3/4 cup", "chocolate chips"), ("1 1/2 tsp", "vanilla extract"), ("2 ounces", "dark chocolate"), ("1/2 tsp", "baking soda")]


def font(n=26):
    return ImageFont.load_default(n)


def recipe_photo(size=(1000, 1300), gap=22, tilt=0, shadow=False, seed=1):
    """Light card with a quantity column and ingredients on a dark grainy counter."""
    rnd = np.random.default_rng(seed)
    bg = np.clip(rnd.normal(55, 22, (size[1], size[0])), 0, 255).astype("uint8")
    im = Image.fromarray(bg).convert("RGB")
    card = Image.new("RGB", (760, 1040), (238, 232, 215))
    d = ImageDraw.Draw(card)
    d.text((40, 40), "Cookies", fill=(70, 70, 70), font=font(44))
    for i, (q, t) in enumerate(ING):
        y = 160 + i * 70
        d.text((40, y), q, fill=(90, 90, 90), font=font())
        d.text((40 + 130 + gap, y), t, fill=(90, 90, 90), font=font())
    if shadow:
        card = Image.blend(card, Image.new("RGB", card.size, (120, 120, 120)), .0)
        sh = Image.linear_gradient("L").resize(card.size).point(lambda v: 255 - v // 4)
        card = Image.composite(card, Image.new("RGB", card.size, (90, 85, 75)), sh)
    if tilt:
        card = card.rotate(tilt, expand=True, fillcolor=(40, 40, 40))
    im.paste(card, (120, 110))
    return im


def two_lists_photo():
    im = recipe_photo()
    d = ImageDraw.Draw(im)
    for i, (q, t) in enumerate(ING[:5]):
        d.text((520, 160 + 110 + i * 70), f"{q} {t}", fill=(90, 90, 90), font=font(22))
    return im


def screenshot(dark=False):
    fg, bg = ((235, 235, 235), (24, 24, 28)) if dark else ((30, 30, 30), (250, 250, 250))
    im = Image.new("RGB", (900, 1200), bg)
    d = ImageDraw.Draw(im)
    for i in range(20):
        d.text((40, 40 + i * 50), f"{i} cup of text line number {i}", fill=fg, font=font())
    return im


def article(cols=2):
    im = Image.new("RGB", (1000, 800), (245, 245, 240))
    d = ImageDraw.Draw(im)
    for c in range(cols):
        for i in range(14):
            d.text((40 + c * 490, 40 + i * 50), f"column {c} sentence {i} about nothing", fill=(20, 20, 20), font=font(24))
    return im


def save(im, p, fmt="PNG", **kw):
    im.save(p, fmt, **kw)
    return p


def g(im):
    return im.convert("L")


# ---------- detector ----------
def test_detector_matches_dark_background_photos():
    assert media.dark_page(g(recipe_photo()))
    assert media.dark_page(g(recipe_photo(tilt=3)))
    assert media.dark_page(g(recipe_photo(shadow=True)))
    assert media.dark_page(g(two_lists_photo()))


def test_detector_ignores_other_images():
    rnd = np.random.default_rng(3)
    noisy = Image.fromarray(np.clip(rnd.normal(60, 25, (900, 900)), 0, 255).astype("uint8"))
    for im in (screenshot(), screenshot(dark=True), article(), Image.new("L", (800, 800), 255), Image.new("L", (800, 800), 128),
               noisy, Image.new("L", (8, 8), 255), Image.new("L", (3, 3))):
        assert not media.dark_page(g(im))
    assert media.dark_page(None) is False  # never raises


# ---------- Tesseract ----------
needs_tess = pytest.mark.skipif(not TESS, reason="tesseract not installed")


def quantities_kept(text):
    return sum(any(ln.strip().startswith(q.split()[0]) and w.split()[0] in ln for ln in text.splitlines()) for q, w in ING)


@needs_tess
def test_new_path_keeps_quantities_at_least_as_well(tmp_path):
    p = save(recipe_photo(), tmp_path / "r.png")
    new = media.ocr_image(p)
    old = subprocess.run(["tesseract", str(save(g(recipe_photo()), tmp_path / "g.png")), "stdout"], capture_output=True, text=True).stdout
    assert new.status == "done" and "Nutella" in new.text
    assert quantities_kept(new.text) >= quantities_kept(old)


@needs_tess
def test_other_shapes_do_not_crash(tmp_path):
    for im in (two_lists_photo(), recipe_photo(tilt=2), recipe_photo(shadow=True), article(), screenshot(dark=True)):
        assert media.ocr_image(save(im, tmp_path / "x.png")).status == "done"


@needs_tess
def test_two_column_light_article_uses_current_command(tmp_path, monkeypatch):
    cmds = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda c, *a, **k: cmds.append(c) or real(c, *a, **k))
    media.ocr_image(save(article(), tmp_path / "a.png"))
    assert len(cmds) == 1 and "--psm" not in cmds[0] and "-c" not in cmds[0]


@needs_tess
def test_exif_rotation_still_applies(tmp_path):
    im = Image.new("RGB", (800, 300), "white")
    ImageDraw.Draw(im).text((20, 100), "ROTATED HELLO", fill="black", font=font(70))
    ex = Image.Exif()
    ex[0x0112] = 6  # stored sideways: display needs a 90 degree turn clockwise
    p = save(im.rotate(90, expand=True), tmp_path / "e.jpg", "JPEG", exif=ex)
    assert "HELLO" in media.ocr_image(p).text.upper()


def fake_tess(monkeypatch, fail_new=None, text="1 cup flour"):
    """Replace the tesseract subprocess: the new flags fail as `fail_new` ('exit' | 'empty' | 'slow'), default settings work."""
    cmds, clock = [], [0.0]
    monkeypatch.setattr(media.time, "monotonic", lambda: clock[0])

    def run(cmd, *a, **k):
        cmds.append((cmd, k.get("timeout")))
        if "thresholding_method=2" in cmd:
            if fail_new == "exit":
                return subprocess.CompletedProcess(cmd, 1, "", "Error: unknown parameter thresholding_method")
            if fail_new == "empty":
                return subprocess.CompletedProcess(cmd, 0, "\n", "")
            if fail_new == "slow":
                clock[0] += k["timeout"]  # the whole remaining budget is spent
                raise subprocess.TimeoutExpired(cmd, k["timeout"])
        return subprocess.CompletedProcess(cmd, 0, text + "\n", "")
    monkeypatch.setattr(media.shutil, "which", lambda n: "/usr/bin/tesseract")
    monkeypatch.setattr(media.subprocess, "run", run)
    return cmds


@pytest.mark.parametrize("mode", ["exit", "empty"])
def test_unsupported_option_falls_back_to_current_command(tmp_path, monkeypatch, mode):
    cmds = fake_tess(monkeypatch, mode)
    r = media.ocr_image(save(recipe_photo(), tmp_path / "r.png"))
    assert r == media.OcrResult("done", "1 cup flour")
    assert len(cmds) == 2 and "--psm" in cmds[0][0] and "--psm" not in cmds[1][0]
    assert cmds[1][1] <= 30 - 0  # remaining time never exceeds the original timeout


def test_timeout_of_new_pass_leaves_no_time_for_fallback(tmp_path, monkeypatch):
    cmds = fake_tess(monkeypatch, "slow")
    r = media.ocr_image(save(recipe_photo(), tmp_path / "r.png"), timeout=5)
    assert r.status == "failed" and "timed out" in r.error and len(cmds) == 1


def test_plain_image_never_gets_new_flags(tmp_path, monkeypatch):
    cmds = fake_tess(monkeypatch)
    media.ocr_image(save(screenshot(dark=True), tmp_path / "s.png"))
    assert len(cmds) == 1 and "thresholding_method=2" not in cmds[0][0]


def test_refresh_mode_skips_non_matching_and_does_not_fall_back(tmp_path, monkeypatch):
    cmds = fake_tess(monkeypatch, "exit")
    assert media.ocr_image(save(screenshot(), tmp_path / "s.png"), refresh=True).status == "skipped"
    assert cmds == []
    assert media.ocr_image(save(recipe_photo(), tmp_path / "r.png"), refresh=True).status == "failed"
    assert len(cmds) == 1


# ---------- one-time refresh ----------
def dark_png_bytes():
    b = io.BytesIO()
    recipe_photo(size=(400, 520)).save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def rf(client, state, monkeypatch):
    """OCR 'done' with old text; refresh calls the fake and report which assets it saw."""
    state.ocr_ready = True
    seen, out = [], {"res": media.OcrResult("done", "1 cup new text")}

    def fake(path, langs="eng", refresh=False, **k):
        seen.append((Path(path).name, refresh))
        return out["res"]
    monkeypatch.setattr(media, "ocr_image", fake)

    def mk(data=None, text="cup old text"):
        iid, aid = up_png(client, data)
        state.repo.set_proc(aid, ocr_status="done", ocr_text=text)
        worker._swap_ocr_text(state, iid, "")
        return iid, aid
    out.update(seen=seen, mk=mk)
    return out


def content(state, iid):
    return state.repo.q1("SELECT content FROM items WHERE id=?", iid)["content"]


def test_refresh_replaces_text_without_duplicating(client, state, rf):
    iid, aid = rf["mk"]()
    snap = state.repo.q1("SELECT title,body,updated_at FROM items WHERE id=?", iid)
    before = content(state, iid)
    assert before.endswith("cup old text")
    process_asset(state, aid, refresh=True)
    assert content(state, iid).count("new text") == 1 and "old text" not in content(state, iid)
    assert state.repo.q1("SELECT title,body,updated_at FROM items WHERE id=?", iid) == snap
    assert [i["id"] for i in client.get("/api/v1/items", params={"q": "new"}).json()["items"]] == [iid]
    assert state.repo.asset_proc(aid)["ocr_status"] == "done"


@pytest.mark.parametrize("res", [media.OcrResult("failed", error="x"), media.OcrResult("done", ""), media.OcrResult("skipped"),
                                 media.OcrResult("unavailable")])
def test_refresh_keeps_old_text_when_new_ocr_fails(state, rf, res):
    iid, aid = rf["mk"]()
    rf["res"] = res
    process_asset(state, aid, refresh=True)
    assert state.repo.asset_proc(aid)["ocr_text"] == "cup old text" and content(state, iid).endswith("cup old text")


def test_normal_job_still_skips_done_assets(state, rf):
    _, aid = rf["mk"]()
    process_asset(state, aid)
    assert rf["seen"] == []


def test_refresh_recheck_at_job_time(client, state, rf):
    cases = {}
    for name in ("trash", "expired", "optout", "failed", "skipped", "pending"):
        cases[name] = rf["mk"]()
    client.delete(f"/api/v1/items/{cases['trash'][0]}")
    state.repo.x("UPDATE items SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", cases["expired"][0])
    for n in ("failed", "skipped", "pending"):
        state.repo.set_proc(cases[n][1], ocr_status=n)
    for n, (_, aid) in cases.items():
        if n != "optout":
            process_asset(state, aid, refresh=True)
    assert rf["seen"] == []
    client.put("/api/v1/settings", json={"ocr_enabled": False})
    process_asset(state, cases["optout"][1], refresh=True)
    assert rf["seen"] == []
    client.put("/api/v1/settings", json={"ocr_enabled": True})
    state.settings.ocr_backfill = False
    process_asset(state, cases["optout"][1], refresh=True)
    assert rf["seen"] == []
    state.settings.ocr_backfill = True
    state.ocr_ready = False
    process_asset(state, cases["optout"][1], refresh=True)
    assert rf["seen"] == []
    state.ocr_ready = True
    process_asset(state, cases["optout"][1], refresh=True)
    assert len(rf["seen"]) == 1 and rf["seen"][0][1] is True


def test_refresh_runs_once_newest_first_and_resumes(client, state, rf):
    a = rf["mk"]()[1]
    b = rf["mk"]()[1]
    pdf_it = client.post("/api/v1/capture?sync=true", files={"file": ("d.pdf", b"%PDF-1.4", "application/pdf")}).json()
    names = {x: state.repo.q1("SELECT stored_name FROM assets WHERE id=?", x)["stored_name"] for x in (a, b)}
    run_worker(state)
    assert [n for n, _ in rf["seen"]] == [names[b], names[a]]  # newest first
    assert state.repo.kv_get(REFRESH_KEY) == {"todo": [], "finished": True}
    assert pdf_it["assets"][0]["id"] not in str(state.repo.kv_get(REFRESH_KEY))
    rf["seen"].clear()
    iid, c = rf["mk"]()
    run_worker(state)  # restart: already finished, a later image is not touched
    assert rf["seen"] == []


def test_refresh_skips_images_the_startup_backfill_finished(client, state, rf, monkeypatch):
    orig = Worker._backfill

    async def slow_start(self, uid):  # force the race: backfill finishes before start() goes on
        await orig(self, uid)
        while self.media_pending:
            await asyncio.sleep(0.01)
    monkeypatch.setattr(Worker, "_backfill", slow_start)
    done = rf["mk"]()[1]
    fresh = up_png(client)[1]  # OCR not run yet: startup backfill does it
    names = {x: state.repo.q1("SELECT stored_name FROM assets WHERE id=?", x)["stored_name"] for x in (done, fresh)}
    run_worker(state)
    assert sorted(rf["seen"]) == sorted([(names[fresh], False), (names[done], True)])  # fresh: backfill only, never refreshed
    assert state.repo.kv_get(REFRESH_KEY) == {"todo": [], "finished": True}


def test_refresh_resumes_from_kv_progress(state, rf):
    a, b = rf["mk"]()[1], rf["mk"]()[1]
    state.repo.kv_set(REFRESH_KEY, {"todo": [a], "finished": False})  # b was handled before the restart
    names = state.repo.q1("SELECT stored_name FROM assets WHERE id=?", a)["stored_name"]
    run_worker(state)
    assert [n for n, _ in rf["seen"]] == [names]
    assert state.repo.kv_get(REFRESH_KEY)["finished"] is True


def test_refresh_off_with_backfill_disabled_or_ocr_missing(state, rf):
    rf["mk"]()
    state.settings.ocr_backfill = False
    run_worker(state)
    assert rf["seen"] == [] and state.repo.kv_get(REFRESH_KEY) is None
    state.settings.ocr_backfill = True
    state.ocr_ready = False
    run_worker(state)
    assert rf["seen"] == [] and state.repo.kv_get(REFRESH_KEY) is None


def test_refresh_job_does_not_collide_with_normal_job(state):
    async def go():
        w = Worker(state)
        w.media_q = asyncio.PriorityQueue()
        w._put_assets(["x"], 0)
        w._put_assets(["x"], 1, True)
        w._put_assets(["x"], 1, True)
        return [(await w.media_q.get())[2:] for _ in range(2)], w.media_q.empty()
    assert asyncio.run(go()) == ([("x", False), ("x", True)], True)
