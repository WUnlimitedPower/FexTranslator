"""SRT, WebVTT and ASS structure-preservation tests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fex.core.errors import DocumentError
from fex.documents import load_document, translate_document

SRT = """1
00:00:01,000 --> 00:00:03,000
Hello <i>world</i>!

2
00:00:04,000 --> 00:00:06,500
Second line
with two rows.
"""

VTT = """WEBVTT

NOTE This is a comment

cue-1
00:00:01.000 --> 00:00:03.000 align:start
Hello <c.yellow>world</c>

00:00:04.000 --> 00:00:06.000
Second cue
"""

ASS = """[Script Info]
Title: Test

[V4+ Styles]
Format: Name, Fontname, Fontsize
Style: Default,Arial,20

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\i1}Hello{\\i0} world, again\\NNext line
Comment: 0,0:00:07.00,0:00:08.00,Default,,0,0,0,,Do not translate this comment
"""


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


def write(tmp_path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("name,text", [("a.srt", SRT), ("a.vtt", VTT), ("a.ass", ASS)])
def test_subtitle_identity_roundtrip(tmp_path, name, text):
    path = write(tmp_path, name, text)
    out = tmp_path / f"id_{name}"
    result = translate_document(
        path, out, Identity(), checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    assert out.read_text(encoding="utf-8") == text


def test_srt_timestamps_numbering_and_tags_preserved(tmp_path):
    path = write(tmp_path, "a.srt", SRT)
    service = FakeService()
    out = tmp_path / "a.fa.srt"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    assert result.status == "completed"
    assert result.translated_units == 4
    text = out.read_text(encoding="utf-8")
    assert "1\n00:00:01,000 --> 00:00:03,000\n" in text
    assert "2\n00:00:04,000 --> 00:00:06,500\n" in text
    assert "ترجمه Hello <i>ترجمه world</i>!" in text
    assert "ترجمه Second line\nترجمه with two rows." in text
    assert not any("00:00" in s for s in service.seen)
    assert not any("<i>" in s for s in service.seen)


def test_vtt_header_note_cue_id_and_settings_preserved(tmp_path):
    path = write(tmp_path, "a.vtt", VTT)
    service = FakeService()
    out = tmp_path / "a.fa.vtt"
    translate_document(path, out, service, checkpoint_dir=tmp_path / "jobs")
    text = out.read_text(encoding="utf-8")
    assert text.startswith("WEBVTT\n")
    assert "NOTE This is a comment" in text
    assert "cue-1\n00:00:01.000 --> 00:00:03.000 align:start\n" in text
    assert "ترجمه Hello <c.yellow>ترجمه world</c>" in text
    assert "00:00:04.000 --> 00:00:06.000\nترجمه Second cue" in text
    assert not any("NOTE" in s or "align:" in s for s in service.seen)


def test_ass_styles_timing_fields_and_override_tags_preserved(tmp_path):
    path = write(tmp_path, "a.ass", ASS)
    service = FakeService()
    out = tmp_path / "a.fa.ass"
    result = translate_document(
        path, out, service, checkpoint_dir=tmp_path / "jobs"
    )
    text = out.read_text(encoding="utf-8")
    assert result.translated_units == 3
    assert "[Script Info]\nTitle: Test\n" in text
    assert "Style: Default,Arial,20" in text
    assert "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\i1}ترجمه Hello" in text
    assert "{\\i0} ترجمه world, again\\Nترجمه Next line" in text
    assert "Comment: 0,0:00:07.00,0:00:08.00,Default,,0,0,0,,Do not translate this comment" in text
    assert not any("Arial" in s or "0:00:" in s for s in service.seen)
    assert not any("{\\i1}" in s for s in service.seen)


def test_invalid_subtitles_raise(tmp_path):
    bad_srt = write(tmp_path, "bad.srt", "not a subtitle file\n")
    with pytest.raises(DocumentError):
        load_document(bad_srt)
    bad_vtt = write(tmp_path, "bad.vtt", "1\n00:00:01.000 --> 00:00:02.000\nHello\n")
    with pytest.raises(DocumentError):
        load_document(bad_vtt)
    bad_ass = write(tmp_path, "bad.ass", "[Script Info]\nTitle: Test\n")
    with pytest.raises(DocumentError):
        load_document(bad_ass)


def test_empty_subtitle_files_raise(tmp_path):
    empty = tmp_path / "empty.srt"
    empty.write_bytes(b"")
    with pytest.raises(DocumentError):
        load_document(empty)
