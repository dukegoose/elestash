"""Text extraction, local transcription, link previews and video-link processing."""
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import logging
import threading
import time
from typing import NamedTuple
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from . import egress_proxy, security

MAX_VIDEO_MINUTES = 60  # shortcut: fixed duration cap for video links; make configurable if asked
VIDEO_HOSTS = ("youtube.com", "youtu.be", "tiktok.com", "instagram.com", "vimeo.com")
TEXT_EXTS = {"txt", "md", "csv", "json"}
MAX_TEXT_CHARS = 200_000
OCR_EXTS = {"jpg", "jpeg", "png", "webp"}
OCR_MAX_PIXELS = 40_000_000
OCR_MAX_DIM = 3000
log = logging.getLogger("elestash.media")


def is_video_url(url: str) -> bool:
    from urllib.parse import urlsplit
    h = (urlsplit(url).hostname or "").lower()
    return any(h == v or h.endswith("." + v) for v in VIDEO_HOSTS)


# ---------- documents ----------
def extract_text_file(path) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(MAX_TEXT_CHARS)


def extract_pdf(path) -> str:
    from pypdf import PdfReader
    r = PdfReader(str(path))
    out, n = [], 0
    for page in r.pages:
        t = page.extract_text() or ""
        out.append(t)
        n += len(t)
        if n > MAX_TEXT_CHARS:
            break
    return "\n".join(out)[:MAX_TEXT_CHARS].strip()


# ---------- transcription ----------
class Transcriber:
    """Lazy faster-whisper (CPU, int8). Audio is first normalised to 16k mono WAV with ffmpeg."""

    def __init__(self, model_name: str, cache_dir):
        self.model_name, self.cache_dir = model_name, str(cache_dir)
        self._m = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return self._m is not None

    def _model(self):
        with self._lock:
            if self._m is None:
                from faster_whisper import WhisperModel
                self._m = WhisperModel(self.model_name, device="cpu", compute_type="int8", download_root=self.cache_dir)
            return self._m

    def transcribe(self, path) -> str:
        with tempfile.TemporaryDirectory() as td:  # decode to disk, not RAM: float32 PCM of a long file is huge
            wav = os.path.join(td, "a.wav")
            subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-t", str(MAX_VIDEO_MINUTES * 60),
                 "-acodec", "pcm_s16le", "-f", "wav", wav],
                check=True, capture_output=True, timeout=600,
            )
            if not os.path.exists(wav) or os.path.getsize(wav) <= 44:  # 44 = bare WAV header
                return ""
            segs, _ = self._model().transcribe(wav, vad_filter=True)
            return " ".join(s.text.strip() for s in segs).strip()


# ---------- links ----------
def link_preview(url: str) -> dict:
    """SSRF-safe fetch -> {title, description, image, text}."""
    r = security.safe_fetch(url)
    ct = r.headers.get("content-type", "")
    if r.status_code >= 400 or ("html" not in ct and "xml" not in ct):
        raise ValueError(f"not a readable page (status {r.status_code}, {ct or 'unknown type'})")
    html = r.text
    soup = BeautifulSoup(html, "lxml")

    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if t and t.get("content"):
                return t["content"].strip()
        return ""

    title = meta("og:title", "twitter:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    import trafilatura
    text = (trafilatura.extract(html, include_comments=False, include_tables=False) or "")[:MAX_TEXT_CHARS]
    image = meta("og:image")
    if image:
        image = urljoin(url, image)
        try:
            if urlsplit(image).scheme not in ("http", "https"):
                raise security.SSRFError("bad scheme")
            security.check_url(image)
        except (security.SSRFError, ValueError):
            image = ""
    return {"title": title, "description": meta("og:description", "description"), "image": image, "text": text}


def _vtt_to_text(vtt: str) -> str:
    lines, last = [], ""
    for ln in vtt.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or "-->" in ln or ln.isdigit():
            continue
        ln = re.sub(r"<[^>]+>", "", ln)
        if ln and ln != last:
            lines.append(ln)
            last = ln
    return " ".join(lines)


def process_video_link(url: str, transcriber: Transcriber, max_mb: int) -> dict:
    """Captions first, then audio-only download + whisper. Always returns metadata; `text`/`method` only on success.
    Raises SSRFError for non-public URLs; other failures are reported in `error`."""
    security.check_url(url)
    if not is_video_url(url):
        raise security.SSRFError("not a supported video host")
    import yt_dlp
    res = {"title": "", "description": "", "uploader": "", "duration": None, "text": "", "method": None, "error": None}
    with tempfile.TemporaryDirectory() as td:
        base = {"quiet": True, "no_warnings": True, "noplaylist": True, "outtmpl": os.path.join(td, "%(id)s.%(ext)s"),
                "socket_timeout": 20,
                # all yt-dlp traffic goes through the SSRF-filtering loopback proxy; an explicit proxy overrides env proxies
                "proxy": f"http://127.0.0.1:{egress_proxy.ensure_started()}"}
        try:
            with yt_dlp.YoutubeDL({**base, "skip_download": True}) as y:
                info = y.extract_info(url, download=False)
            res.update(title=info.get("title") or "", description=(info.get("description") or "")[:2000],
                       uploader=info.get("uploader") or "", duration=info.get("duration"))
            if (info.get("duration") or 0) > MAX_VIDEO_MINUTES * 60:
                res["error"] = f"longer than {MAX_VIDEO_MINUTES} min cap"
                return res
            try:
                with yt_dlp.YoutubeDL({**base, "skip_download": True, "writesubtitles": True, "writeautomaticsub": True,
                                       "subtitleslangs": ["en", "en-orig", "en-US"], "subtitlesformat": "vtt"}) as y:
                    y.download([url])
            except Exception:
                pass  # fall back to audio-only download + local Whisper
            subs = glob.glob(os.path.join(td, "*.vtt"))
            if subs:
                text = _vtt_to_text(Path(subs[0]).read_text(errors="replace"))
                if text:
                    return {**res, "text": text[:MAX_TEXT_CHARS], "method": "captions"}
            with yt_dlp.YoutubeDL({**base, "format": "bestaudio/best", "max_filesize": max_mb * 1024 * 1024}) as y:
                y.download([url])
            audio = [f for f in glob.glob(os.path.join(td, "*")) if not f.endswith(".vtt")]
            if not audio:
                res["error"] = "audio download skipped (too large or unavailable)"
                return res
            text = transcriber.transcribe(audio[0])
            return {**res, "text": text[:MAX_TEXT_CHARS], "method": "transcript"} if text else {**res, "error": "empty transcript"}
        except Exception as e:  # blocked / private / geo / network: keep URL + metadata, flag #needs-media
            res["error"] = str(e)[:300]
            return res


# ---------- image text (Tesseract, run as a subprocess without a shell) ----------
class OcrResult(NamedTuple):
    status: str  # done | failed | unavailable
    text: str = ""
    error: str = ""


def split_langs(langs: str) -> list[str]:
    return [l.strip() for l in re.split(r"[+,]", langs) if l.strip()]


def check_ocr(langs: str) -> bool:
    """Startup check. False (with a warning) when Tesseract is not installed; ValueError when a requested language is missing."""
    if not shutil.which("tesseract"):
        log.warning("ELESTASH_OCR is on but `tesseract` was not found on PATH: image text search is disabled. Install tesseract-ocr or set ELESTASH_OCR=false.")
        return False
    out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=30)
    have = {l.strip() for l in (out.stdout + out.stderr).splitlines()[1:] if l.strip()}
    missing = [l for l in split_langs(langs) if l not in have]
    if missing or not split_langs(langs):
        raise ValueError(f"ELESTASH_OCR_LANGS: Tesseract language data not installed for: {', '.join(missing) or langs!r}. "
                         f"Installed: {', '.join(sorted(have)) or 'none'}. Install the matching tesseract-ocr-<lang> package or change ELESTASH_OCR_LANGS.")
    return True


def _otsu(a) -> int:
    import numpy as np
    h = np.bincount(a.ravel(), minlength=256).astype(float)
    w0, m = np.cumsum(h), np.cumsum(h * np.arange(256))
    w1 = w0[-1] - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        var = (m[-1] * w0 - m * w0[-1]) ** 2 / (w0 * w1)  # between-class variance, up to a constant
    return int(np.nanargmax(np.nan_to_num(var, nan=-1)))


def dark_page(gray) -> bool:
    """True for a large light page surrounded mainly by a much darker background (grayscale PIL image). Never raises.
    Tesseract's global threshold is pulled down by such a background and loses line starts; screenshots and blanks do not match."""
    try:
        import numpy as np
        from PIL import Image, ImageFilter
        if min(gray.size) < 32:
            return False
        s = gray.copy()
        s.thumbnail((300, 300), Image.Resampling.BOX)
        a = np.asarray(s.filter(ImageFilter.MedianFilter(5)))
        mask = a > _otsu(a)
        if not mask.any() or mask.all():
            return False
        frac = float(mask.mean())
        edge = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]])
        return bool(.12 <= frac <= .80 and float(a[mask].mean() - a[~mask].mean()) >= 80
                    and float(a[~mask].mean()) < 140 and float(edge.mean()) < .45)
    except Exception:
        return False


DARK_PAGE_ARGS = ["-c", "thresholding_method=2", "--psm", "4"]  # Sauvola local threshold + single column


def ocr_image(path, langs="eng", timeout=30, max_pixels=OCR_MAX_PIXELS, max_dim=OCR_MAX_DIM, max_chars=MAX_TEXT_CHARS,
              refresh=False) -> OcrResult:
    """Never raises. JPEG/PNG/WebP only (first frame of animated files). Photos of a light page on a dark background use a
    local threshold, falling back to the default settings if that pass fails or is empty and time remains.
    refresh=True: only the dark-page pass, no fallback; status "skipped" when the image does not match."""
    from PIL import Image, ImageOps
    if not shutil.which("tesseract"):
        return OcrResult("unavailable", error="tesseract not installed")
    deadline = time.monotonic() + timeout
    try:
        with Image.open(path) as im:
            if im.format not in ("JPEG", "PNG", "WEBP"):
                return OcrResult("failed", error="unsupported image type")
            if im.width * im.height > max_pixels:  # header only: nothing decoded yet
                return OcrResult("failed", error=f"image too large ({im.width}x{im.height})")
            im.seek(0)
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P"):  # transparent screenshots: flatten onto white
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, "white")
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            im.thumbnail((max_dim, max_dim))
            gray = im.convert("L")
            dark = dark_page(gray)
            if refresh and not dark:
                return OcrResult("skipped")
            tries = [DARK_PAGE_ARGS] + ([] if refresh else [[]]) if dark else [[]]
            r = None
            with tempfile.TemporaryDirectory() as td:
                src = os.path.join(td, "in.png")
                gray.save(src)
                for extra in tries:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    try:
                        r = subprocess.run(["tesseract", src, "stdout", "-l", "+".join(split_langs(langs)) or "eng", *extra],
                                           capture_output=True, text=True, errors="replace", timeout=left,
                                           env={**os.environ, "OMP_THREAD_LIMIT": "1"})
                    except subprocess.TimeoutExpired:
                        continue
                    if r.returncode == 0 and r.stdout.strip():
                        break
        if r is None:
            return OcrResult("failed", error=f"timed out after {timeout}s")
        if r.returncode != 0:
            return OcrResult("failed", error=(r.stderr.strip() or f"tesseract exit {r.returncode}")[:200])
        return OcrResult("done", r.stdout.strip()[:max_chars])
    except Exception as e:  # corrupt/truncated files, decompression bombs, disk errors
        return OcrResult("failed", error=f"{type(e).__name__}: {e}"[:200])


# ---------- PDF first-page preview (pypdfium2 in its own process) ----------
def render_pdf_preview(pdf_path, out_path, width=600, max_height=900, timeout=30) -> str | None:
    """Render page 1 to a JPEG at out_path. Returns None on success, else a short error (and no file is left behind)."""
    out = Path(out_path)
    try:
        r = subprocess.run([sys.executable, "-m", "backend.pdf_preview_worker", str(pdf_path), str(out), str(width), str(max_height)],
                           capture_output=True, text=True, errors="replace", timeout=timeout, cwd=Path(__file__).resolve().parent.parent)
        if r.returncode == 0 and out.is_file():
            return None
        err = (r.stderr.strip().splitlines() or [f"renderer exit {r.returncode}"])[-1][:200]
    except subprocess.TimeoutExpired:
        err = f"timed out after {timeout}s"
    except Exception as e:
        err = str(e)[:200]
    out.unlink(missing_ok=True)
    return err
