"""Fex desktop pages."""

from .about import AboutPage  # noqa: F401
from .base import BasePage, ScrollPage  # noqa: F401
from .dashboard import DashboardPage  # noqa: F401
from .history import HistoryPage  # noqa: F401
from .quality_checker import QualityCheckerPage  # noqa: F401
from .settings import SettingsPage  # noqa: F401
from .style_analyzer import StyleAnalyzerPage  # noqa: F401
from .terminology import TerminologyPage  # noqa: F401
from .translator import TranslatorPage  # noqa: F401

__all__ = [
    "AboutPage",
    "BasePage",
    "DashboardPage",
    "HistoryPage",
    "QualityCheckerPage",
    "ScrollPage",
    "SettingsPage",
    "StyleAnalyzerPage",
    "TerminologyPage",
    "TranslatorPage",
]
