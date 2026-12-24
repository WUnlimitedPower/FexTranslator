"""Background workers for the desktop UI.

Translation is the one operation that can take seconds, so it runs in a
:class:`QThread` and reports progress through queued signals.  A tiny generic
worker is also used for network-adjacent actions (Telegram connection tests)
so the window never freezes.
"""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from fex.gui import adapters


class TranslationWorker(QThread):
    """Runs ``service.translate`` off the GUI thread."""

    progress = Signal(object)  # ProgressEvent (or anything the service emits)
    succeeded = Signal(object)  # TranslationResult
    failed = Signal(str)

    def __init__(
        self,
        service: Any,
        text: str,
        style: str,
        *,
        save_history: bool = True,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.text = text
        self.style = style
        self.save_history = save_history
        self._last_stage = ""

    def _on_progress(self, event: Any) -> None:
        try:
            self.progress.emit(event)
        except RuntimeError:
            pass

    def run(self) -> None:  # noqa: D401 - Qt override
        try:
            result = self.service.translate(
                self.text,
                style=self.style,
                progress=self._on_progress,
                save_history=self.save_history,
            )
        except Exception as exc:  # noqa: BLE001 - the UI shows the message
            message = str(exc).strip() or type(exc).__name__
            self.failed.emit(adapters.redact_token(message))
            return
        self.succeeded.emit(result)


class CallWorker(QThread):
    """Run a zero-argument callable in a thread and emit its result/error."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function: Callable[[], Any], parent: Any = None) -> None:
        super().__init__(parent)
        self.function = function

    def run(self) -> None:  # noqa: D401 - Qt override
        try:
            result = self.function()
        except Exception as exc:  # noqa: BLE001
            message = str(exc).strip() or type(exc).__name__
            self.failed.emit(adapters.redact_token(message))
            return
        self.succeeded.emit(result)
