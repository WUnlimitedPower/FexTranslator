"""Structure-preservation tests for JSON, YAML, XML, CSV and PO."""

from __future__ import annotations

import csv
import io
import json
from types import SimpleNamespace

import pytest
import yaml

from fex.core.errors import DocumentError, DocumentFormatError
from fex.documents import load_document, translate_document


class FakeService:
    def __init__(self, prefix: str = "ترجمه ") -> None:
        self.prefix = prefix
        self.seen: list[str] = []

    def translate(self, text, options=None, save_history=False):
        self.seen.append(text)
        translated = self.prefix + text
        return SimpleNamespace(translation=translated, text=translated)


class Identity:
    def translate(self, text, options=None, save_history=False):
        return SimpleNamespace(translation=text)


JSON_DATA = {
    "id": "abc123",
    "title": "Hello world",
    "url": "https://example.com/hello",
    "count": 3,
    "active": True,
    "nested": {
        "description": "A nice day",
        "tags": ["news", "world"],
        "slug": "hello-world",
    },
    "empty": "",
    "items": [{"name": "First item", "code": "print(1)"}],
}

YAML_TEXT = """title: Hello world
id: abc123
url: https://example.com/x
items:
  - name: First item
    code: print(1)
  - name: Second item
nested:
  description: A nice day
"""

XML_TEXT = """<?xml version="1.0" encoding="UTF-8"?>
<root id="7" title="Greeting">
  <name>Hello world</name>
  <url>https://example.com/x</url>
  <code>print("hi")</code>
  <p>Hello <b>bold</b> tail.</p>
</root>
"""

CSV_TEXT = 'id,title,url,notes\nabc,"Hello, world",https://x.com,"A note with ""quotes"""\nxyz,Another item,http://y.com,Second note\n'

PO_TEXT = '''msgid ""
msgstr ""
"Language: en\\n"
"Content-Type: text/plain; charset=UTF-8\\n"

#. Translator comment
#: src/app.py:12
#, python-format
msgid "Hello %s"
msgstr ""

msgctxt "menu"
msgid "Open file"
msgstr ""

msgid "One item"
msgid_plural "%d items"
msgstr[0] ""
msgstr[1] ""

msgid "https://example.com"
msgstr "https://example.com"

#, fuzzy
msgid "Fuzzy string"
msgstr "Old translation"
'''


def write(tmp_path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- JSON
def test_json_structure_keys_and_skips(tmp_path):
    path = write(tmp_path, "a.json", json.dumps(JSON_DATA, indent=2) + "\n")
    service = FakeService()
    out = tmp_path / "a.fa.json"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    assert list(data.keys()) == list(JSON_DATA.keys())
    assert list(data["nested"].keys()) == list(JSON_DATA["nested"].keys())
    assert data["id"] == "abc123"
    assert data["url"] == "https://example.com/hello"
    assert data["count"] == 3 and data["active"] is True
    assert data["empty"] == ""
    assert data["title"] == "ترجمه Hello world"
    assert data["nested"]["description"] == "ترجمه A nice day"
    assert data["nested"]["tags"] == ["ترجمه news", "ترجمه world"]
    assert data["nested"]["slug"] == "hello-world"
    assert data["items"][0]["name"] == "ترجمه First item"
    assert data["items"][0]["code"] == "print(1)"
    assert result.status == "completed"
    assert result.total_units == 9
    assert result.translated_units == 5
    assert result.skipped_units == 4
    assert out.read_text(encoding="utf-8").endswith("\n")
    assert not any("https://" in s for s in service.seen)
    assert not any("abc123" in s for s in service.seen)


def test_json_identity_roundtrip_semantics(tmp_path):
    path = write(tmp_path, "a.json", json.dumps(JSON_DATA, indent=2) + "\n")
    out = tmp_path / "id.fa.json"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    assert json.loads(out.read_text(encoding="utf-8")) == JSON_DATA


def test_json_invalid_raises(tmp_path):
    with pytest.raises(DocumentFormatError):
        load_document(write(tmp_path, "bad.json", "{not json"))


# --------------------------------------------------------------------------- YAML
def test_yaml_structure_keys_order_and_skips(tmp_path):
    path = write(tmp_path, "a.yaml", YAML_TEXT)
    service = FakeService()
    out = tmp_path / "a.fa.yaml"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    data = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert list(data.keys()) == ["title", "id", "url", "items", "nested"]
    assert data["title"] == "ترجمه Hello world"
    assert data["id"] == "abc123"
    assert data["url"] == "https://example.com/x"
    assert [item["name"] for item in data["items"]] == [
        "ترجمه First item",
        "ترجمه Second item",
    ]
    assert data["items"][0]["code"] == "print(1)"
    assert data["nested"]["description"] == "ترجمه A nice day"
    assert result.total_units == 7
    assert result.translated_units == 4
    assert result.skipped_units == 3
    assert not any("https://" in s for s in service.seen)


def test_yaml_identity_roundtrip_semantics(tmp_path):
    path = write(tmp_path, "a.yaml", YAML_TEXT)
    out = tmp_path / "id.fa.yaml"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    assert yaml.safe_load(out.read_text(encoding="utf-8")) == yaml.safe_load(YAML_TEXT)


def test_yaml_multi_document_order_preserved(tmp_path):
    text = "---\ntitle: First document\n---\ntitle: Second document\n"
    path = write(tmp_path, "multi.yaml", text)
    out = tmp_path / "multi.fa.yaml"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    docs = list(yaml.safe_load_all(out.read_text(encoding="utf-8")))
    assert len(docs) == 2
    assert docs[0]["title"] == "ترجمه First document"
    assert docs[1]["title"] == "ترجمه Second document"


def test_yaml_invalid_raises(tmp_path):
    with pytest.raises(DocumentFormatError):
        load_document(write(tmp_path, "bad.yaml", "title: [unclosed\n"))


# ---------------------------------------------------------------------------- XML
def _xml_signature(element):
    return (
        element.tag,
        element.text,
        element.tail,
        list(element.attrib.items()),
        [_xml_signature(child) for child in element],
    )


def test_xml_tags_attributes_order_and_skips(tmp_path):
    from lxml import etree

    path = write(tmp_path, "a.xml", XML_TEXT)
    service = FakeService()
    out = tmp_path / "a.fa.xml"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    root = etree.parse(str(out)).getroot()
    assert root.tag == "root"
    assert list(root.attrib.items()) == [("id", "7"), ("title", "ترجمه Greeting")]
    assert root.findtext("name") == "ترجمه Hello world"
    assert root.findtext("url") == "https://example.com/x"
    assert root.findtext("code") == 'print("hi")'
    assert root.find("p").text == "ترجمه Hello "
    assert root.find("p")[0].text == "ترجمه bold"
    assert root.find("p")[0].tail == "ترجمه  tail."
    assert result.translated_units == 5
    assert result.skipped_units == 0
    assert not any("https://" in s for s in service.seen)
    assert not any('print("hi")' in s for s in service.seen)
    assert out.read_text(encoding="utf-8").endswith("\n")


def test_xml_identity_roundtrip_semantics(tmp_path):
    from lxml import etree

    path = write(tmp_path, "a.xml", XML_TEXT)
    out = tmp_path / "id.fa.xml"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    original = etree.fromstring(XML_TEXT.encode("utf-8"))
    rendered = etree.parse(str(out)).getroot()
    assert _xml_signature(rendered) == _xml_signature(original)


def test_xml_invalid_raises(tmp_path):
    with pytest.raises(DocumentFormatError):
        load_document(write(tmp_path, "bad.xml", "<root><unclosed></root>"))


def test_xml_code_only_has_no_units(tmp_path):
    path = write(tmp_path, "code.xml", "<root><code>print(1)</code></root>")
    doc = load_document(path)
    assert doc.units == []
    with pytest.raises(DocumentError):
        translate_document(
            path, tmp_path / "code.fa.xml", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )


# ---------------------------------------------------------------------------- CSV
def test_csv_headers_quoting_order_and_skips(tmp_path):
    path = write(tmp_path, "a.csv", CSV_TEXT)
    service = FakeService()
    out = tmp_path / "a.fa.csv"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    rows = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert rows[0] == ["id", "title", "url", "notes"]
    assert rows[1][0] == "abc"
    assert rows[1][1] == "ترجمه Hello, world"
    assert rows[1][2] == "https://x.com"
    assert rows[1][3] == 'ترجمه A note with "quotes"'
    assert rows[2][1] == "ترجمه Another item"
    assert result.total_units == 8
    assert result.translated_units == 4
    assert result.skipped_units == 4
    # A comma inside the translated cell must stay quoted.
    assert '"ترجمه Hello, world"' in out.read_text(encoding="utf-8")
    assert not any("https://" in s for s in service.seen)


def test_csv_identity_roundtrip_semantics(tmp_path):
    path = write(tmp_path, "a.csv", CSV_TEXT)
    out = tmp_path / "id.fa.csv"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    original = list(csv.reader(io.StringIO(CSV_TEXT)))
    rendered = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert rendered == original


def test_csv_quote_all_and_semicolon_dialects_preserved(tmp_path):
    quote_all = '"id","title"\n"1","Hello world"\n'
    path = write(tmp_path, "q.csv", quote_all)
    out = tmp_path / "q.fa.csv"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered = out.read_text(encoding="utf-8")
    assert '"id","title"' in rendered
    assert '"1","ترجمه Hello world"' in rendered

    semicolon = "id;title\n1;Hello world\n"
    path2 = write(tmp_path, "s.csv", semicolon)
    out2 = tmp_path / "s.fa.csv"
    translate_document(path2, out2, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rendered2 = out2.read_text(encoding="utf-8")
    assert rendered2.startswith("id;title\n")
    assert "1;ترجمه Hello world" in rendered2


def test_csv_multiline_quoted_cell(tmp_path):
    text = 'id,title\n1,"Hello\nworld"\n'
    path = write(tmp_path, "m.csv", text)
    out = tmp_path / "m.fa.csv"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    rows = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8"))))
    assert rows[1][1] == "ترجمه Hello\nworld"


def test_csv_empty_and_header_only(tmp_path):
    with pytest.raises(DocumentError):
        load_document(write(tmp_path, "blank.csv", "  \n"))
    header_only = write(tmp_path, "header.csv", "id,title\n")
    doc = load_document(header_only)
    assert doc.units == []
    with pytest.raises(DocumentError):
        translate_document(
            header_only, tmp_path / "header.fa.csv", FakeService(),
            checkpoint_dir=tmp_path / "jobs",
        )


# ----------------------------------------------------------------------------- PO
def test_po_comments_flags_references_plurals_and_context(tmp_path):
    import polib

    path = write(tmp_path, "a.po", PO_TEXT)
    service = FakeService()
    out = tmp_path / "a.fa.po"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    po = polib.pofile(str(out))
    by_msgid = {entry.msgid: entry for entry in po}
    hello = by_msgid["Hello %s"]
    assert hello.msgstr == "ترجمه Hello %s"
    assert hello.comment == "Translator comment"
    assert list(hello.occurrences) == [("src/app.py", "12")]
    assert "python-format" in hello.flags
    open_file = by_msgid["Open file"]
    assert open_file.msgctxt == "menu"
    assert open_file.msgstr == "ترجمه Open file"
    plural = by_msgid["One item"]
    assert plural.msgid_plural == "%d items"
    assert plural.msgstr_plural[0] == "ترجمه One item"
    assert plural.msgstr_plural[1] == "ترجمه %d items"
    assert by_msgid["https://example.com"].msgstr == "https://example.com"
    fuzzy = by_msgid["Fuzzy string"]
    assert fuzzy.msgstr == "Old translation"
    assert "fuzzy" in fuzzy.flags
    assert result.status == "completed"
    assert result.translated_units == 4
    assert result.skipped_units == 1
    assert result.total_units == 5
    assert not any("https://" in s for s in service.seen)


def test_po_header_metadata_preserved(tmp_path):
    import polib

    path = write(tmp_path, "a.po", PO_TEXT)
    out = tmp_path / "a.fa.po"
    translate_document(path, out, FakeService(), checkpoint_dir=tmp_path / "jobs")
    po = polib.pofile(str(out))
    assert po.metadata["Language"] == "en"
    assert "text/plain" in po.metadata["Content-Type"]


def test_po_identity_does_not_modify_translations(tmp_path):
    import polib

    text = 'msgid ""\nmsgstr ""\n"Language: en\\n"\n\nmsgid "Hello"\nmsgstr "Salam"\n'
    path = write(tmp_path, "a.po", text)
    out = tmp_path / "id.fa.po"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    entries = [e for e in polib.pofile(str(out)) if e.msgid]
    assert entries[0].msgstr == "Salam"


def test_po_invalid_and_empty(tmp_path):
    empty = tmp_path / "empty.po"
    empty.write_bytes(b"")
    with pytest.raises(DocumentError):
        load_document(empty)
    junk = write(tmp_path, "junk.po", "this is not a po file at all\n")
    with pytest.raises(DocumentError):
        load_document(junk)


def test_po_identity_roundtrip_loads(tmp_path):
    import polib

    path = write(tmp_path, "a.po", PO_TEXT)
    out = tmp_path / "id.fa.po"
    translate_document(path, out, Identity(), checkpoint_dir=tmp_path / "jobs")
    po = polib.pofile(str(out))
    assert len([e for e in po if e.msgid]) == 5
