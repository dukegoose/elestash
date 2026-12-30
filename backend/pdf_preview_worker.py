"""Render page 1 of a PDF to a JPEG. Runs as its own process (python -m backend.pdf_preview_worker PDF OUT WIDTH MAX_HEIGHT)
so a malformed file can only kill this process, and PDFium is never shared between server threads."""
import os
import sys

MAX_PAGE_PT = 14400  # PDF's own limit is 200 inches


def main(pdf, out, width, max_height):
    import pypdfium2 as pdfium
    tmp = out + ".part"
    try:
        doc = pdfium.PdfDocument(pdf)  # encrypted or corrupt files raise here
        if len(doc) < 1:
            raise ValueError("PDF has no pages")
        page = doc[0]
        w, h = page.get_size()
        if not (0 < w <= MAX_PAGE_PT and 0 < h <= MAX_PAGE_PT):
            raise ValueError(f"unsupported page size {w:.0f}x{h:.0f}")
        scale = min(width / w, max_height / h)
        if w * scale < 1 or h * scale < 1:
            raise ValueError("page proportions too extreme")
        page.render(scale=scale).to_pil().convert("RGB").save(tmp, "JPEG", quality=80)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
