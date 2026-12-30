"""The official F-Orbit artwork must drive every shipped icon asset."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "F-Orbit Global Translator Icon.png"
SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def test_official_source_is_square() -> None:
    assert SOURCE.is_file(), "the official F-Orbit artwork is missing"
    with Image.open(SOURCE) as image:
        assert image.width == image.height
        assert image.width >= 512


def test_all_png_sizes_are_derived_from_the_official_artwork() -> None:
    with Image.open(SOURCE) as source:
        reference = source.convert("RGB")
    for directory in (ROOT / "resources" / "icons", ROOT / "packaging" / "icons"):
        for size in SIZES:
            path = directory / f"fex-{size}.png"
            assert path.is_file(), path
            with Image.open(path) as image:
                assert image.size == (size, size), path
                assert image.mode == "RGBA", path
                expected = reference.resize((size, size), Image.Resampling.LANCZOS)
                diff = ImageChops.difference(image.convert("RGB"), expected)
                mean = sum(ImageStat.Stat(diff).mean) / 3.0
                assert mean == 0.0, f"{path} is not a faithful aspect-preserving scale"
    assert (ROOT / "resources" / "icons" / "fex.png").read_bytes() == (
        ROOT / "resources" / "icons" / "fex-512.png"
    ).read_bytes()


def test_svg_wrappers_embed_the_new_artwork() -> None:
    expected = hashlib.sha256((ROOT / "resources" / "icons" / "fex-512.png").read_bytes()).hexdigest()
    for path in (ROOT / "resources" / "icons" / "fex.svg", ROOT / "packaging" / "fex-icon.svg"):
        text = path.read_text("utf-8")
        assert 'viewBox="0 0 512 512"' in text
        match = re.search(r'xlink:href="data:image/png;base64,([^"]+)"', text)
        assert match, f"{path} does not embed the raster artwork"
        payload = base64.b64decode(match.group(1))
        assert hashlib.sha256(payload).hexdigest() == expected
        assert "<path" not in text and "linearGradient" not in text
