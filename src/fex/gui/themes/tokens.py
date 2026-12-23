"""Colour tokens for the Fex Translator desktop UI.

Dark: deep navy/charcoal surfaces with an aqua/cyan accent.
Light: clean cool-white surfaces with navy text.
Every colour used by the stylesheet or by custom-painted widgets comes from a
:class:`Tokens` instance so a theme switch is a single atomic operation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields

from PySide6.QtGui import QColor

DEFAULT_ACCENT = "#22d3ee"
_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def valid_hex(value: object, fallback: str = DEFAULT_ACCENT) -> str:
    text = str(value or "").strip()
    return text if _HEX_RE.match(text) else fallback


def rgb(value: str) -> tuple[int, int, int]:
    text = valid_hex(value).lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def to_hex(red: int, green: int, blue: int) -> str:
    clamp = lambda v: max(0, min(255, int(round(v))))  # noqa: E731
    return f"#{clamp(red):02x}{clamp(green):02x}{clamp(blue):02x}"


def mix(first: str, second: str, amount: float) -> str:
    """Blend ``first`` towards ``second`` by ``amount`` (0..1)."""
    amount = max(0.0, min(1.0, float(amount)))
    a, b = rgb(first), rgb(second)
    return to_hex(*(a[i] + (b[i] - a[i]) * amount for i in range(3)))


def lighten(value: str, amount: float) -> str:
    return mix(value, "#ffffff", amount)


def darken(value: str, amount: float) -> str:
    return mix(value, "#000000", amount)


def alpha(value: str, amount: float) -> str:
    """Qt stylesheet ``rgba(...)`` string."""
    r, g, b = rgb(value)
    return f"rgba({r}, {g}, {b}, {int(round(max(0.0, min(1.0, amount)) * 255))})"


def qcolor(value: str, amount: float | None = None) -> QColor:
    """Return a :class:`QColor` for custom painting, optionally translucent."""
    colour = QColor(valid_hex(value))
    if amount is not None:
        colour.setAlphaF(max(0.0, min(1.0, float(amount))))
    return colour


@dataclass(frozen=True)
class Tokens:
    mode: str
    bg: str
    bg_alt: str
    surface: str
    surface2: str
    surface3: str
    input_bg: str
    border: str
    border_strong: str
    text: str
    muted: str
    faint: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    on_accent: str
    success: str
    warning: str
    danger: str
    info: str
    violet: str
    shadow: str
    shadow_strong: str
    scrollbar: str
    scrollbar_hover: str
    hero_start: str
    hero_end: str

    @property
    def is_dark(self) -> bool:
        return self.mode == "dark"

    def color(self, name: str, amount: float | None = None) -> QColor:
        """QColor for a token name (``accent``, ``text``, ``success``...)."""
        if name in {f.name for f in fields(self)}:
            return qcolor(getattr(self, name), amount)
        return qcolor(self.accent, amount)

    def qss_vars(self) -> dict[str, str]:
        """Every placeholder the stylesheet template can reference."""
        data = {f.name: getattr(self, f.name) for f in fields(self)}
        dark = self.is_dark
        data.update(
            accent_soft=alpha(self.accent, 0.18 if dark else 0.13),
            accent_soft_strong=alpha(self.accent, 0.28 if dark else 0.2),
            accent_ring=alpha(self.accent, 0.42 if dark else 0.35),
            success_soft=alpha(self.success, 0.16 if dark else 0.12),
            warning_soft=alpha(self.warning, 0.16 if dark else 0.12),
            danger_soft=alpha(self.danger, 0.16 if dark else 0.11),
            info_soft=alpha(self.info, 0.16 if dark else 0.12),
            violet_soft=alpha(self.violet, 0.18 if dark else 0.12),
            selection=alpha(self.accent, 0.34 if dark else 0.26),
            border_soft=alpha(self.border_strong, 0.6),
            hover_overlay=alpha("#ffffff", 0.05) if dark else alpha("#0f1c33", 0.04),
            surface_glass=alpha(self.surface, 0.86),
            sidebar_bg=self.surface,
            topbar_bg=alpha(self.bg, 0.0),
            muted_on_accent=alpha(self.on_accent, 0.72),
        )
        return data


def build_tokens(mode: str, accent: str = DEFAULT_ACCENT) -> Tokens:
    """Build a coherent token set for ``dark`` or ``light``."""
    accent = valid_hex(accent)
    dark = mode != "light"
    if dark:
        tokens = Tokens(
            mode="dark",
            bg="#0a101d",
            bg_alt="#0d1627",
            surface="#101a2c",
            surface2="#15233a",
            surface3="#1b2c48",
            input_bg="#0c1525",
            border="#1e2f4d",
            border_strong="#2b4268",
            text="#e9eff9",
            muted="#94a7c5",
            faint="#6c809f",
            accent=accent,
            accent_hover=lighten(accent, 0.16),
            accent_pressed=darken(accent, 0.14),
            accent_text=lighten(accent, 0.08),
            on_accent="#05131f",
            success="#34d399",
            warning="#fbbf24",
            danger="#fb7185",
            info="#38bdf8",
            violet="#a78bfa",
            shadow=alpha("#000000", 0.42),
            shadow_strong=alpha("#000000", 0.58),
            scrollbar=alpha("#8ea4c6", 0.22),
            scrollbar_hover=alpha("#8ea4c6", 0.42),
            hero_start=accent,
            hero_end=darken(accent, 0.32),
        )
    else:
        tokens = Tokens(
            mode="light",
            bg="#f2f5fa",
            bg_alt="#e9eef7",
            surface="#ffffff",
            surface2="#f5f8fd",
            surface3="#eaf0f8",
            input_bg="#ffffff",
            border="#dce5f1",
            border_strong="#c0cee2",
            text="#0f1c33",
            muted="#56688a",
            faint="#7e8fa9",
            accent=accent,
            accent_hover=lighten(accent, 0.12),
            accent_pressed=darken(accent, 0.16),
            accent_text=darken(accent, 0.4),
            on_accent="#04121d",
            success="#0f9f74",
            warning="#c2740a",
            danger="#e11d48",
            info="#0284c7",
            violet="#7c3aed",
            shadow=alpha("#0f1c33", 0.14),
            shadow_strong=alpha("#0f1c33", 0.22),
            scrollbar=alpha("#5f7396", 0.28),
            scrollbar_hover=alpha("#5f7396", 0.5),
            hero_start=accent,
            hero_end=darken(accent, 0.28),
        )
    return tokens


_FONT_BASE: dict[str, float] = {
    "body": 13.0,
    "small": 12.0,
    "caption": 11.0,
    "tiny": 10.0,
    "button": 12.5,
    "h1": 26.0,
    "h2": 18.0,
    "h3": 14.5,
    "stat": 27.0,
    "stat_sm": 20.0,
    "brand": 15.5,
    "editor": 14.5,
    "editor_fa": 15.5,
    "section": 12.0,
}


def font_sizes(scale: float = 1.0) -> dict[str, int]:
    """Pixel font sizes for the stylesheet and custom-painted widgets."""
    try:
        factor = min(1.4, max(0.85, float(scale)))
    except (TypeError, ValueError):
        factor = 1.0
    return {name: max(9, int(round(base * factor))) for name, base in _FONT_BASE.items()}
