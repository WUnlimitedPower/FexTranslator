"""EPUB, DOCX and PDF import/export tests."""

from __future__ import annotations

import zipfile
from types import SimpleNamespace

import pytest

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents import load_document, translate_document


class FakeService:
    def __init__(self, prefix: str = "ترجمه ") -> None:
        self.prefix = prefix

    def translate(self, text, options=None, save_history=False):
        translated = self.prefix + text
        return SimpleNamespace(translation=translated, text=translated)


class Identity:
    def translate(self, text, options=None, save_history=False):
        return SimpleNamespace(translation=text)


# --------------------------------------------------------------------------- EPUB
def _make_epub(path):
    from ebooklib import epub

    book = epub.EpubBook()
    book.set_identifier("fex-test-book")
    book.set_title("Book Title")
    book.set_language("en")
    book.add_author("Author Name")

    css = epub.EpubItem(
        uid="style",
        file_name="style/main.css",
        media_type="text/css",
        content=b"body { color: red; }",
    )
    book.add_item(css)

    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    image = epub.EpubItem(
        uid="image",
        file_name="images/pixel.png",
        media_type="image/png",
        content=png,
    )
    book.add_item(image)

    chapter = epub.EpubHtml(title="Chapter One", file_name="chap_1.xhtml", lang="en")
    chapter.content = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter One</title>'
        '<link rel="stylesheet" href="style/main.css"/></head><body>'
        "<h1>Chapter One</h1>"
        "<p>Hello <b>world</b> from the book.</p>"
        '<script>alert("code")</script>'
        '<p><img src="images/pixel.png" alt="A pixel"/></p>'
        "</body></html>"
    )
    book.add_item(chapter)
    book.toc = [epub.Link("chap_1.xhtml", "Chapter One", "chap1")]
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", chapter]
    epub.write_epub(str(path), book)
    return png


def _epub_items(book):
    return {item.get_name(): item for item in book.get_items()}


def test_epub_structure_metadata_css_images_and_toc_preserved(tmp_path):
    from ebooklib import epub
    from lxml import etree

    source = tmp_path / "book.epub"
    png = _make_epub(source)
    original_book = epub.read_epub(str(source))
    original_items = _epub_items(original_book)
    original_chapter = original_items["chap_1.xhtml"].get_content()
    original_css = original_items["style/main.css"].get_content()
    original_nav = original_items["nav.xhtml"].get_content()

    doc = load_document(source)
    assert doc.format == "epub"
    assert doc.metadata["title"] == "Book Title"
    assert doc.metadata["creator"] == "Author Name"
    assert doc.metadata["spine_count"] == 2
    assert doc.units

    out = tmp_path / "book.fa.epub"
    result = translate_document(
        source, out, FakeService(), checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    assert result.translated_units > 0

    translated = epub.read_epub(str(out))
    assert translated.get_metadata("DC", "title")[0][0] == "Book Title"
    assert translated.get_metadata("DC", "creator")[0][0] == "Author Name"
    assert translated.get_metadata("DC", "language")[0][0] == "en"
    assert [(item.title, item.href) for item in translated.toc] == [
        ("Chapter One", "chap_1.xhtml")
    ]
    assert [(name, linear) for name, linear in translated.spine] == [
        (name, linear) for name, linear in original_book.spine
    ]

    items = _epub_items(translated)
    assert items["style/main.css"].get_content() == original_css
    assert items["images/pixel.png"].get_content() == png
    assert items["nav.xhtml"].get_content() == original_nav

    chapter = items["chap_1.xhtml"].get_content()
    assert chapter != original_chapter
    root = etree.fromstring(chapter, etree.XMLParser(recover=True))
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    h1 = root.find(".//x:h1", ns)
    assert h1 is not None and h1.text.startswith("ترجمه ")
    b = root.find(".//x:b", ns)
    assert b is not None and b.text == "ترجمه world"
    script = root.find(".//x:script", ns)
    assert script is not None and script.text == 'alert("code")'
    img = root.find(".//x:img", ns)
    assert img is not None
    assert img.get("src") == "images/pixel.png"
    assert img.get("alt") == "ترجمه A pixel"
    assert "from the book." in "".join(root.itertext()) or "ترجمه" in "".join(root.itertext())


def test_epub_identity_roundtrip_semantics(tmp_path):
    from ebooklib import epub
    from lxml import etree

    source = tmp_path / "book.epub"
    _make_epub(source)
    out = tmp_path / "id.fa.epub"
    translate_document(source, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    original = epub.read_epub(str(source))
    rendered = epub.read_epub(str(out))
    original_items = _epub_items(original)
    rendered_items = _epub_items(rendered)
    assert original_items["style/main.css"].get_content() == rendered_items["style/main.css"].get_content()
    original_root = etree.fromstring(
        original_items["chap_1.xhtml"].get_content(), etree.XMLParser(recover=True)
    )
    rendered_root = etree.fromstring(
        rendered_items["chap_1.xhtml"].get_content(), etree.XMLParser(recover=True)
    )
    assert "".join(original_root.itertext()) == "".join(rendered_root.itertext())
    assert [(item.title, item.href) for item in rendered.toc] == [
        (item.title, item.href) for item in original.toc
    ]


def test_epub_invalid_raises(tmp_path):
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"not a zip")
    with pytest.raises(DocumentFormatError):
        load_document(bad)
    empty = tmp_path / "empty.epub"
    empty.write_bytes(b"")
    with pytest.raises(DocumentError):
        load_document(empty)


# --------------------------------------------------------------------------- DOCX
def _make_docx(path):
    from docx import Document as DocxDocument
    from PIL import Image

    image_path = path.parent / "pixel.png"
    Image.new("RGB", (20, 20), "red").save(image_path)
    doc = DocxDocument()
    doc.add_heading("My Heading", level=1)
    paragraph = doc.add_paragraph("Hello ")
    bold = paragraph.add_run("bold")
    bold.bold = True
    paragraph.add_run(" and normal text.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "First cell"
    table.cell(0, 1).text = "Second cell"
    table.cell(1, 0).text = "Third cell"
    table.cell(1, 1).text = "Fourth cell"
    doc.add_picture(str(image_path))
    doc.add_paragraph("Paragraph with image above.")
    doc.save(str(path))


def _main_docx_part_bytes(path):
    with zipfile.ZipFile(path) as archive:
        return archive.read("word/document.xml")


def test_docx_paragraphs_headings_tables_images_styles(tmp_path):
    from docx import Document as DocxDocument

    source = tmp_path / "a.docx"
    _make_docx(source)
    original = DocxDocument(str(source))
    original_paragraph_count = len(original.paragraphs)
    original_table_count = len(original.tables)
    original_image_count = len(original.inline_shapes)

    doc = load_document(source)
    assert doc.format == "docx"
    assert any(unit.kind == "heading" for unit in doc.units)
    assert any("First cell" == unit.source for unit in doc.units)
    assert doc.metadata["inline_shapes"] == 1

    out = tmp_path / "a.fa.docx"
    result = translate_document(
        source, out, FakeService(), checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    translated = DocxDocument(str(out))
    assert len(translated.paragraphs) == original_paragraph_count
    assert len(translated.tables) == original_table_count
    assert len(translated.inline_shapes) == original_image_count

    paragraphs = {p.text for p in translated.paragraphs}
    assert "ترجمه My Heading" in paragraphs
    assert "ترجمه Hello bold and normal text." in paragraphs
    assert "ترجمه Paragraph with image above." in paragraphs
    heading = [p for p in translated.paragraphs if p.style.name.startswith("Heading")][0]
    assert heading.style.name == "Heading 1"
    cells = [cell.text for row in translated.tables[0].rows for cell in row.cells]
    assert cells == [
        "ترجمه First cell",
        "ترجمه Second cell",
        "ترجمه Third cell",
        "ترجمه Fourth cell",
    ]
    # Image bytes survive inside the package.
    with zipfile.ZipFile(source) as z1, zipfile.ZipFile(out) as z2:
        media1 = {n: z1.read(n) for n in z1.namelist() if n.startswith("word/media/")}
        media2 = {n: z2.read(n) for n in z2.namelist() if n.startswith("word/media/")}
    assert media1 and media1 == media2


def test_docx_identity_roundtrip_text(tmp_path):
    from docx import Document as DocxDocument

    source = tmp_path / "a.docx"
    _make_docx(source)
    out = tmp_path / "id.fa.docx"
    translate_document(source, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    original = DocxDocument(str(source))
    rendered = DocxDocument(str(out))
    assert [p.text for p in rendered.paragraphs] == [p.text for p in original.paragraphs]
    assert [[c.text for c in row.cells] for row in rendered.tables[0].rows] == [
        [c.text for c in row.cells] for row in original.tables[0].rows
    ]
    assert len(rendered.inline_shapes) == len(original.inline_shapes)


def test_docx_invalid_and_images_only(tmp_path):
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a docx")
    with pytest.raises(DocumentFormatError):
        load_document(bad)

    from docx import Document as DocxDocument
    from PIL import Image

    image = tmp_path / "only.png"
    Image.new("RGB", (10, 10), "blue").save(image)
    doc = DocxDocument()
    doc.add_picture(str(image))
    source = tmp_path / "image-only.docx"
    doc.save(str(source))
    loaded = load_document(source)
    assert loaded.units == []
    with pytest.raises(DocumentError):
        translate_document(
            source, tmp_path / "image-only.fa.docx", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )


# ---------------------------------------------------------------------------- PDF
def _make_pdf(path, pages):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path), pagesize=A4)
    for lines in pages:
        y = 740
        for line in lines:
            pdf.drawString(72, y, line)
            y -= 20
        pdf.showPage()
    pdf.save()


class PageMarkerService:
    def translate(self, text, options=None, save_history=False):
        if "First" in text:
            return SimpleNamespace(translation="FA1 " + text)
        if "Second" in text:
            return SimpleNamespace(translation="FA2 " + text)
        return SimpleNamespace(translation="FA " + text)


def test_pdf_import_order_and_reflowed_rtl_export(tmp_path):
    from pypdf import PdfReader

    source = tmp_path / "a.pdf"
    _make_pdf(source, [["First page text."], ["Second page text."]])
    doc = load_document(source)
    assert doc.format == "pdf"
    assert doc.metadata["pages"] == 2
    assert [u.source for u in doc.units] == ["First page text.", "Second page text."]
    assert [u.meta["page"] for u in doc.units] == [1, 2]

    out = tmp_path / "a.fa.pdf"
    result = translate_document(
        source, out, PageMarkerService(), checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    assert result.translated_units == 2
    assert out.read_bytes().startswith(b"%PDF")
    reader = PdfReader(str(out))
    assert len(reader.pages) == 2
    assert "FA1" in (reader.pages[0].extract_text() or "")
    assert "FA2" not in (reader.pages[0].extract_text() or "")
    assert "FA2" in (reader.pages[1].extract_text() or "")


def test_pdf_persian_export_is_readable(tmp_path):
    from pypdf import PdfReader

    source = tmp_path / "a.pdf"
    _make_pdf(source, [["Good morning friend."]])
    out = tmp_path / "a.fa.pdf"
    translate_document(
        source, out, FakeService(), checkpoint_dir=tmp_path / "jobs"
    )
    reader = PdfReader(str(out))
    assert len(reader.pages) >= 1
    extracted = "".join(page.extract_text() or "" for page in reader.pages)
    assert extracted.strip()
    assert out.stat().st_size > 1000  # embedded Vazirmatn font


def test_pdf_identity_order(tmp_path):
    from pypdf import PdfReader

    source = tmp_path / "a.pdf"
    _make_pdf(source, [["First page text."], ["Second page text."]])
    out = tmp_path / "id.fa.pdf"
    translate_document(source, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    reader = PdfReader(str(out))
    assert "First page text." in (reader.pages[0].extract_text() or "")
    assert "Second page text." in (reader.pages[1].extract_text() or "")


def test_pdf_without_text_layer_and_invalid_pdf(tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    blank = tmp_path / "blank.pdf"
    pdf = canvas.Canvas(str(blank), pagesize=A4)
    pdf.showPage()
    pdf.save()
    with pytest.raises(DocumentError) as excinfo:
        load_document(blank)
    assert "text layer" in str(excinfo.value).lower()

    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    with pytest.raises(DocumentFormatError):
        load_document(bad)
