"""Tests for reading course files. All test files are created on the fly in tmp_path."""

import docx
import pytest
from PIL import Image, ImageDraw, ImageFont

from study_coach import files
from study_coach.files import read_document

FRENCH_LINES = [
    "Le théorème de Pythagore à l'école",
    "Leçon : les élèves étudient où ça va",
    "Énergie cinétique et forces élémentaires",
]


def make_text_pdf(path, text):
    """A tiny one-page PDF with a real text layer (written by hand, no extra library needed)."""
    stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))


def accent_font(size):
    """A system font that has accented letters (Pillow's built-in font draws them as boxes)."""
    for name in ["arial.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/System/Library/Fonts/Supplemental/Arial.ttf", "LiberationSans-Regular.ttf"]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    pytest.skip("no font with accented letters found on this computer")


def make_scanned_pdf(path, lines):
    """A 'scanned' PDF: a picture of text, with no text layer at all."""
    image = Image.new("RGB", (1240, 1754), "white")  # an A4 page at 150 dpi
    draw = ImageDraw.Draw(image)
    font = accent_font(40)
    for i, line in enumerate(lines):
        draw.text((100, 150 + i * 90), line, fill="black", font=font)
    image.save(path, "PDF", resolution=150)


def test_reads_text_and_markdown(tmp_path):
    note = tmp_path / "notes.md"
    note.write_text("# Cours\nLa cellule est l'unité du vivant.", encoding="utf-8")
    assert read_document(str(note)) == "# Cours\nLa cellule est l'unité du vivant."


def test_reads_docx_paragraphs_and_tables_in_order(tmp_path):
    document = docx.Document()
    document.add_paragraph("Chapitre 1 : les fractions")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Notion", "Exemple"
    table.cell(1, 0).text, table.cell(1, 1).text = "Moitié", "1/2"
    document.add_paragraph("Fin du chapitre")
    path = tmp_path / "cours.docx"
    document.save(path)

    text = read_document(str(path))
    assert text.split("\n") == ["Chapitre 1 : les fractions", "Notion | Exemple", "Moitié | 1/2", "Fin du chapitre"]


def test_docx_merged_cells_are_kept_once(tmp_path):
    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Titre"
    table.cell(1, 0).text, table.cell(1, 1).text = "0", "0"
    path = tmp_path / "merged.docx"
    document.save(path)
    assert read_document(str(path)).split("\n") == ["Titre", "0 | 0"]


def test_reads_text_pdf_without_ocr(tmp_path, monkeypatch):
    def no_ocr(*args):
        raise AssertionError("OCR should not run on a normal PDF")

    monkeypatch.setattr(files, "_ocr_pages", no_ocr)
    path = tmp_path / "course.pdf"
    make_text_pdf(path, "Photosynthesis turns light into chemical energy.")
    assert "Photosynthesis turns light into chemical energy." in read_document(str(path))


def test_ocr_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "MAX_OCR_PAGES", 2)
    monkeypatch.setattr(files, "_ocr_pages", lambda path, pages: [(i, f"page {i} read by OCR") for i in pages])
    path = tmp_path / "scan.pdf"
    blank = Image.new("RGB", (200, 200), "white")
    blank.save(path, "PDF", save_all=True, append_images=[blank, blank])

    text = read_document(str(path))
    assert "page 0 read by OCR" in text and "page 1 read by OCR" in text
    assert "page 2" not in text
    assert "only the first 2 scanned pages" in text


@pytest.mark.slow
def test_scanned_pdf_is_read_with_ocr_including_french_accents(tmp_path, capfd):
    path = tmp_path / "scan.pdf"
    make_scanned_pdf(path, FRENCH_LINES + ["Hello world: the mitochondria is key"])

    text = read_document(str(path))
    for line in FRENCH_LINES:
        assert line.replace(" ", "") in text.replace(" ", "")  # OCR is not always exact about spaces
    assert "mitochondria" in text
    assert capfd.readouterr().out == ""  # nothing printed to stdout (the MCP server talks over stdout)


@pytest.mark.parametrize(
    "name, message",
    [("old.doc", "Save as"), ("slides.pptx", "Unsupported file type"), ("missing.txt", "File not found")],
)
def test_clear_errors(tmp_path, name, message):
    path = tmp_path / name
    if name != "missing.txt":
        path.write_bytes(b"hello")
    with pytest.raises(ValueError, match=message):
        read_document(str(path))


def test_broken_docx_gives_clear_error(tmp_path):
    path = tmp_path / "broken.docx"
    path.write_bytes(b"not a real word file")
    with pytest.raises(ValueError, match="real Word"):
        read_document(str(path))


def test_long_text_is_cut(tmp_path):
    path = tmp_path / "long.txt"
    path.write_text("a" * (files.MAX_CHARS + 100), encoding="utf-8")
    assert read_document(str(path)).endswith("[... text cut because the file is very long ...]")


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
def test_text_files_keep_french_accents_in_any_windows_encoding(tmp_path, encoding):
    path = tmp_path / "cours.txt"
    path.write_bytes("Résumé : la leçon à réviser, ça va.".encode(encoding))
    assert read_document(str(path)) == "Résumé : la leçon à réviser, ça va."
