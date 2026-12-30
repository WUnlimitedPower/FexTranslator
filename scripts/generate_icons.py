#!/usr/bin/env python3
"""Generate the Fex Translator icon set from the official artwork.

The official artwork is a square PNG kept at the repository root as
``F-Orbit Global Translator Icon.png``.  This script preserves its aspect ratio
and any alpha channel, emits the PNG sizes used by Qt / hicolor / the bundle
fallback, and writes a self-contained SVG wrapper (embedded PNG) for the
``scalable`` icon-theme slot so no old vector icon can remain in use.

Usage::

    .venv/bin/python scripts/generate_icons.py
    .venv/bin/python scripts/generate_icons.py --source "/path/to/icon.png"
"""

from __future__ import annotations

import argparse
import base64
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "F-Orbit Global Translator Icon.png"
SIZES = (16, 24, 32, 48, 64, 128, 256, 512)


def load_square(source: Path) -> Image.Image:
    image = Image.open(source)
    image.load()
    if image.width != image.height:
        print(f"warning: source is {image.width}x{image.height}; preserving aspect ratio in a square canvas", file=sys.stderr)
        side = max(image.width, image.height)
        if image.mode in ("RGBA", "LA"):
            canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            converted = image.convert("RGBA")
            canvas.paste(converted, ((side - image.width) // 2, (side - image.height) // 2))
            image = canvas
        else:
            canvas = Image.new("RGB", (side, side), (0, 0, 0))
            canvas.paste(image.convert("RGB"), ((side - image.width) // 2, (side - image.height) // 2))
            image = canvas
    # Icons are RGBA for Qt/GTK; an opaque source keeps fully opaque alpha.
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    return image


def render_sizes(image: Image.Image, sizes: tuple[int, ...]) -> dict[int, Image.Image]:
    return {
        size: image.resize((size, size), Image.Resampling.LANCZOS)
        for size in sizes
    }


def save_pngs(images: dict[int, Image.Image], target_dir: Path, include_source_name: bool) -> list[Path]:
    target_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for size, image in images.items():
        path = target_dir / f"fex-{size}.png"
        image.save(path, "PNG", optimize=True)
        written.append(path)
    if include_source_name:
        path = target_dir / "fex.png"
        images[max(images)].save(path, "PNG", optimize=True)
        written.append(path)
    return written


def svg_data_uri(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def write_svg_wrapper(image: Image.Image, path: Path) -> None:
    """A valid SVG that renders the official raster artwork at any slot size."""
    side = image.width
    uri = svg_data_uri(image)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        f'width="{side}" height="{side}" viewBox="0 0 {side} {side}">\n'
        f'  <title>Fex Translator</title>\n'
        f'  <image width="{side}" height="{side}" preserveAspectRatio="xMidYMid meet" '
        f'xlink:href="{uri}"/>\n'
        f'</svg>\n'
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, "utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Fex Translator icon assets")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="official square source image")
    args = parser.parse_args(argv)
    source = args.source.expanduser().resolve()
    if not source.is_file():
        print(f"Source image not found: {source}", file=sys.stderr)
        return 2
    image = load_square(source)
    images = render_sizes(image, SIZES)
    resources = ROOT / "resources" / "icons"
    packaging = ROOT / "packaging" / "icons"
    written = save_pngs(images, resources, include_source_name=True)
    written += save_pngs(images, packaging, include_source_name=False)
    write_svg_wrapper(images[512], resources / "fex.svg")
    write_svg_wrapper(images[512], ROOT / "packaging" / "fex-icon.svg")
    print(f"Source: {source} ({image.width}x{image.height}, {image.mode})")
    for path in written:
        print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size} bytes)")
    for path in (resources / "fex.svg", ROOT / "packaging" / "fex-icon.svg"):
        print(f"wrote {path.relative_to(ROOT)} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
