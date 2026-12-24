"""About page: identity, features, technical details and credits (no invented URLs)."""

from __future__ import annotations

import platform
from typing import Any

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from fex.gui import adapters, icons
from fex.gui.fonts import make_font
from fex.gui.formatting import fmt_mb_from_bytes, truncate
from fex.gui.themes.state import current_font_sizes, current_tokens
from fex.gui.themes.tokens import darken, lighten
from fex.gui.widgets import (
    Badge,
    Card,
    IconBadge,
    KeyValueRow,
    SectionHeader,
    label,
)
from fex.gui.widgets.base import watch_theme
from fex.gui.pages.base import ScrollPage
from fex.version import APP_NAME, APP_VERSION, COPYRIGHT, CREATOR, DESCRIPTION, HOMEPAGE, PRIMARY_LANGUAGE_DIRECTION


class HeroBanner(QWidget):
    """Branded header card painted with the active accent gradient."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = APP_NAME
        self._subtitle = DESCRIPTION
        self._creator = f"Created by {CREATOR}"
        self._badge = "Private · Offline"
        self._pixmap = icons.brand_pixmap(104)
        self.setFixedHeight(158)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"{APP_NAME} — {self._creator}")
        watch_theme(self)

    @staticmethod
    def _is_dark(hex_colour: str) -> bool:
        try:
            colour = QColor(hex_colour)
            luminance = (0.2126 * colour.redF() + 0.7152 * colour.greenF() + 0.0722 * colour.blueF())
            return luminance < 0.45
        except Exception:
            return False

    def paintEvent(self, event: Any) -> None:  # noqa: N802
        tokens = current_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor(lighten(tokens.accent, 0.16)))
        gradient.setColorAt(0.55, QColor(tokens.accent))
        gradient.setColorAt(1.0, QColor(darken(tokens.accent, 0.38)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(rect, 22.0, 22.0)

        # Decorative rings on the right.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.5))
        cx, cy = rect.right() - 80.0, rect.center().y()
        painter.drawEllipse(QRectF(cx - 110, cy - 110, 220, 220))
        painter.drawEllipse(QRectF(cx - 60, cy - 60, 120, 120))

        # Logo tile.
        logo_size = 92
        logo_rect = QRectF(26.0, (rect.height() - logo_size) / 2.0, logo_size, logo_size)
        if not self._pixmap.isNull():
            painter.drawPixmap(logo_rect, self._pixmap, QRectF(self._pixmap.rect()))

        text_colour = QColor("#f7fbff") if self._is_dark(tokens.accent) else QColor(tokens.on_accent)
        muted = QColor(text_colour)
        muted.setAlphaF(0.82)
        fonts = current_font_sizes()
        x = 138.0
        width = rect.width() - x - 26.0
        title_font = make_font(max(26, int(fonts.get("h1", 26) * 1.15)), QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(text_colour)
        title_metrics = QFontMetricsF(title_font)
        painter.drawText(
            QRectF(x, 28.0, width, title_metrics.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._title,
        )
        row_y = 28.0 + title_metrics.height() + 4.0
        body_font = make_font(max(12, fonts.get("body", 13)), QFont.Weight.Normal)
        painter.setFont(body_font)
        body_metrics = QFontMetricsF(body_font)
        subtitle = body_metrics.elidedText(self._subtitle, Qt.TextElideMode.ElideRight, int(width))
        painter.setPen(muted)
        painter.drawText(
            QRectF(x, row_y, width, body_metrics.height()),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            subtitle,
        )
        footer_y = rect.bottom() - 38.0
        creator_font = make_font(max(11, fonts.get("small", 12)), QFont.Weight.DemiBold)
        painter.setFont(creator_font)
        painter.setPen(text_colour)
        painter.drawText(
            QRectF(x, footer_y, width * 0.62, 22.0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._creator,
        )
        # Small pill on the right of the footer.
        pill_font = make_font(max(10, fonts.get("caption", 11)), QFont.Weight.DemiBold)
        pill_metrics = QFontMetricsF(pill_font)
        pill_width = pill_metrics.horizontalAdvance(self._badge) + 24.0
        pill_rect = QRectF(rect.right() - 26.0 - pill_width, footer_y + 1.0, pill_width, 22.0)
        painter.setPen(QPen(QColor(text_colour.red(), text_colour.green(), text_colour.blue(), 60), 1.0))
        painter.setBrush(QColor(text_colour.red(), text_colour.green(), text_colour.blue(), 26))
        painter.drawRoundedRect(pill_rect, 11.0, 11.0)
        painter.setFont(pill_font)
        painter.setPen(text_colour)
        painter.drawText(pill_rect, int(Qt.AlignmentFlag.AlignCenter), self._badge)
        painter.end()


class FeatureTile(Card):
    def __init__(self, icon: str, tone: str, title: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent, margins=(16, 14, 16, 14), spacing=8)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        top.addWidget(IconBadge(icon, tone, 34), 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(label(title, "h3"), 1)
        self.body.addLayout(top)
        self.body.addWidget(label(text, "small", wrap=True))


class AboutPage(ScrollPage):
    page_key = "about"
    title = "About"
    subtitle = "Fex Translator — private, offline English → Persian translation"

    def __init__(self, service: Any, host: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(service, host, parent)
        self.details_rows: dict[str, KeyValueRow] = {}
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        self.hero = HeroBanner()
        self.content.addWidget(self.hero)

        # At-a-glance row.
        glance = Card()
        glance_layout = QHBoxLayout()
        glance_layout.setContentsMargins(0, 0, 0, 0)
        glance_layout.setSpacing(12)
        self.version_badge = Badge(f"Version {APP_VERSION}", "accent")
        self.direction_badge = Badge(PRIMARY_LANGUAGE_DIRECTION, "info")
        self.runtime_badge = Badge("Qt Widgets · no WebEngine", "neutral")
        self.offline_badge = Badge("100% local", "success")
        for badge in (self.version_badge, self.direction_badge, self.runtime_badge, self.offline_badge):
            glance_layout.addWidget(badge)
        glance_layout.addStretch(1)
        glance.body.addLayout(glance_layout)
        self.version_line = label("", "caption")
        glance.body.addWidget(self.version_line)
        self.content.addWidget(glance)

        # Features grid.
        self.content.addWidget(SectionHeader("What Fex does", "A small, focused desktop translator built for games, books and technical text"))
        features = QGridLayout()
        features.setContentsMargins(0, 0, 0, 0)
        features.setHorizontalSpacing(14)
        features.setVerticalSpacing(14)
        tiles = [
            (
                "translate",
                "accent",
                "Offline translation",
                "English → Persian through the local LocalTranslate model. No cloud AI, no account and no internet required.",
            ),
            (
                "style",
                "violet",
                "Style that fits",
                "Natural, conversational, strongly colloquial, neutral, formal and literary presets, plus local style analysis.",
            ),
            (
                "book",
                "info",
                "Protected terminology",
                "Glossary terms, names, placeholders, numbers, URLs, emails, code and game formatting codes survive translation.",
            ),
            (
                "shield",
                "success",
                "Quality checks",
                "A local score with concrete warnings and suggestions — coverage, untranslated English, numbers, punctuation and more.",
            ),
            (
                "lock",
                "warning",
                "Private by default",
                "Settings, history and terminology live in a local SQLite database. Telegram reporting is opt-in and never sends content.",
            ),
            (
                "file",
                "accent",
                "Text and documents",
                "Open and export plain text; EPUB, DOCX, PDF, subtitles and more appear when the optional documents package is available.",
            ),
        ]
        for index, (icon, tone, title, text) in enumerate(tiles):
            tile = FeatureTile(icon, tone, title, text)
            features.addWidget(tile, index // 3, index % 3)
        for column in range(3):
            features.setColumnStretch(column, 1)
        self.content.addLayout(features)

        # Technical details.
        details_card = Card()
        details_card.body.addWidget(SectionHeader("Technical details", "Read from this installation at runtime"))
        columns = QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(28)
        left_column = QVBoxLayout()
        left_column.setContentsMargins(0, 0, 0, 0)
        right_column = QVBoxLayout()
        right_column.setContentsMargins(0, 0, 0, 0)
        left_keys = [
            ("Engine", ""),
            ("Model", ""),
            ("Model size", ""),
            ("Direction", PRIMARY_LANGUAGE_DIRECTION),
            ("Runtime", ""),
            ("Interface", "PySide6 · Qt Widgets (no WebEngine)"),
        ]
        right_keys = [
            ("Version", APP_VERSION),
            ("Build", ""),
            ("Creator", CREATOR),
            ("Storage", "Local SQLite database"),
            ("Fonts", "Vazirmatn (bundled) · SIL OFL"),
            ("License", "MIT · fonts under SIL OFL"),
        ]
        for key, value in left_keys:
            row = KeyValueRow(key, value or "—")
            self.details_rows[key] = row
            left_column.addWidget(row)
        for key, value in right_keys:
            row = KeyValueRow(key, value or "—")
            self.details_rows[key] = row
            right_column.addWidget(row)
        left_column.addStretch(1)
        right_column.addStretch(1)
        columns.addLayout(left_column, 1)
        columns.addLayout(right_column, 1)
        details_card.body.addLayout(columns)
        self.content.addWidget(details_card)

        # Credits + privacy statement.
        credits_card = Card()
        credits_card.body.addWidget(SectionHeader("Credits & licence", "The people and projects that make Fex possible"))
        self.credits_label = label("", "small", wrap=True, selectable=True)
        credits_card.body.addWidget(self.credits_label)
        self.privacy_note = label(
            "Fex Translator never sends translation content anywhere. Telegram reporting, when you enable it, carries only "
            "messages written by an agent and goes exclusively through a SOCKS5 proxy. Token usage is not tracked by the "
            "local engine and is shown as N/A — it is never invented.",
            "small",
            wrap=True,
        )
        credits_card.body.addWidget(self.privacy_note)
        self.copyright_label = label(COPYRIGHT, "caption")
        credits_card.body.addWidget(self.copyright_label)
        self.content.addWidget(credits_card)
        self.content.addStretch(1)

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        info = adapters.version_info(self.service)
        engine = adapters.engine_dict(self.service)
        version = info.get("version") or APP_VERSION
        build = info.get("build") or ""
        self.version_badge.setText(f"Version {version}")
        self.version_line.setText(
            f"{info.get('name', APP_NAME)} · version {version}" + (f" · build {build}" if build else "")
        )
        engine_name = str(engine.get("display_name") or engine.get("name") or "Not available")
        model_name = str(engine.get("model_name") or "Not reported")
        model_size = fmt_mb_from_bytes(engine.get("model_size_bytes"))
        python_version = platform.python_version()
        try:
            from PySide6 import __version__ as pyside_version

            runtime = f"Python {python_version} · PySide6 {pyside_version}"
        except Exception:
            runtime = f"Python {python_version}"
        self.details_rows["Engine"].set_value(engine_name)
        self.details_rows["Model"].set_value(model_name)
        self.details_rows["Model size"].set_value(model_size)
        self.details_rows["Runtime"].set_value(runtime)
        self.details_rows["Build"].set_value(build or "—")
        self.details_rows["Creator"].set_value(str(info.get("creator") or CREATOR))
        self.credits_label.setText(
            f"Created by {CREATOR}. Primary engine: LocalTranslate (dev.ters.LocalTranslate CLI); the Argos adapter is "
            "optional. Interface and vector icons are original work drawn with QPainter. Bundled typeface: Vazirmatn, "
            "licensed under the SIL Open Font License. Built with PySide6 / Qt."
        )

    def on_show(self) -> None:
        self.refresh()
