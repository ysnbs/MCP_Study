"""Reads course and exam files (PDF, DOCX, TXT, MD) into plain text.

Scanned PDFs (pages that are only a picture) are read with OCR (text recognition).
"""

import contextlib
import sys
from pathlib import Path

MAX_CHARS = 80_000  # keep the text small enough for the AI to read in one go
MIN_PAGE_CHARS = 20  # a PDF page with less text than this is probably a scan
MAX_OCR_PAGES = 30  # OCR takes ~1-3 seconds per page, so we stop after this many

_ocr_engine = None  # loaded the first time we meet a scanned page (it is slow to load)


def read_document(file_path: str) -> str:
    path = Path(file_path).expanduser()
    if not path.exists():
        raise ValueError(f"File not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        text = _read_pdf(path)
    elif suffix == ".docx":
        text = _read_docx(path)
    elif suffix == ".doc":
        raise ValueError("Old Word files (.doc) are not supported. Open it in Word and 'Save as' .docx, then try again.")
    elif suffix in (".txt", ".md"):
        text = _read_text_file(path)
    else:
        raise ValueError(f"Unsupported file type '{suffix}'. Use a .pdf, .docx, .txt or .md file.")

    text = text.strip()
    if not text:
        raise ValueError("No text found in this file (it may be empty, or a scan that is too blurry to read).")
    return limit_text(text)


def limit_text(text: str) -> str:
    """Cut very long texts so the AI can still read everything in one go."""
    text = text.strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n\n[... text cut because the file is very long ...]"
    return text


def _read_text_file(path: Path) -> str:
    """Windows Notepad can save text as UTF-8, UTF-16 or the old Windows encoding (cp1252).
    Try them in order so French accents (é, à, ç) are never lost."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")  # also removes the invisible BOM at the start
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n")  # Windows line endings -> normal ones


def _read_pdf(path: Path) -> str:
    """Read the text layer of each page; pages without text (scans) go through OCR."""
    from pypdf import PdfReader  # imported here: the hosted server never reads PDFs itself

    pages = [page.extract_text() or "" for page in PdfReader(path).pages]
    scanned = [i for i, page_text in enumerate(pages) if len(page_text.strip()) < MIN_PAGE_CHARS]

    if scanned:
        for i, page_text in _ocr_pages(path, scanned[:MAX_OCR_PAGES]):
            pages[i] = page_text
    text = "\n\n".join(pages)
    if len(scanned) > MAX_OCR_PAGES:
        text += f"\n\n[... only the first {MAX_OCR_PAGES} scanned pages were read with OCR, {len(scanned) - MAX_OCR_PAGES} were skipped ...]"
    return text


def _ocr_pages(path: Path, page_numbers: list[int]):
    """Turn each scanned page into an image and read the text on it. Yields (page_number, text)."""
    import numpy as np
    import pypdfium2 as pdfium

    engine = _get_ocr_engine()
    pdf = pdfium.PdfDocument(path)
    try:
        for i in page_numbers:
            image = pdf[i].render(scale=2).to_pil()  # scale 2 = 144 dpi, sharp enough for OCR
            with contextlib.redirect_stdout(sys.stderr):  # stdout is reserved for the MCP protocol
                result = engine(np.array(image.convert("RGB")))
            yield i, "\n".join(result.txts or [])
    finally:
        pdf.close()


def _get_ocr_engine():
    global _ocr_engine
    if _ocr_engine is None:
        # RapidOCR ships its models inside the pip package (no download, no Tesseract needed).
        # Its default recognition model reads English and French accents (é, è, à, ç...).
        with contextlib.redirect_stdout(sys.stderr):
            from rapidocr import RapidOCR

            _ocr_engine = RapidOCR(params={"Global.log_level": "error"})
    return _ocr_engine


def _read_docx(path: Path) -> str:
    """Read paragraphs and tables of a Word file, in the order they appear."""
    import docx  # the python-docx package
    from docx.table import Table

    try:
        document = docx.Document(str(path))
    except Exception:
        raise ValueError(f"Could not open '{path.name}'. Is it a real Word (.docx) file?")

    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                cells, seen = [], set()
                for cell in row.cells:
                    if id(cell._tc) not in seen:  # a merged cell shows up several times: keep it once
                        seen.add(id(cell._tc))
                        cells.append(cell.text.strip())
                lines.append(" | ".join(cells))
        else:
            lines.append(block.text)
    return "\n".join(lines)
