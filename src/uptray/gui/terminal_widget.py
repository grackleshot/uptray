"""Embedded terminal: xterm.js via WebEngine, with a plain-text fallback."""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QKeyEvent, QResizeEvent, QShowEvent, QTextCursor
from PySide6.QtWidgets import QPlainTextEdit, QVBoxLayout, QWidget

from uptray.gui.find_bar import FindBar, apply_text_matches, find_text_matches

if TYPE_CHECKING:
    from collections.abc import Callable

_WEBENGINE_AVAILABLE = False
try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    _WEBENGINE_AVAILABLE = True
except ImportError:
    QWebChannel = object  # type: ignore[misc, assignment]
    QWebEngineView = object  # type: ignore[misc, assignment]


def webengine_available() -> bool:
    """Return True when Qt WebEngine can host xterm.js."""
    return _WEBENGINE_AVAILABLE


class _Bridge(QObject):
    """JS → Python input bridge for xterm.js."""

    input_received = Signal(str)
    find_requested = Signal()
    search_result = Signal(int, int)

    @Slot(str)
    def sendInput(self, data: str) -> None:  # noqa: N802 — JS API
        self.input_received.emit(data)

    @Slot()
    def requestFind(self) -> None:  # noqa: N802 — JS API
        self.find_requested.emit()

    @Slot(int, int)
    def reportSearchResult(self, index: int, total: int) -> None:  # noqa: N802 — JS API
        self.search_result.emit(index, total)


class TerminalWidget(QWidget):
    """PTY display surface with optional xterm.js rendering."""

    input_ready = Signal(str)
    ready = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._on_resize: Callable[[int, int], None] | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._use_web = _WEBENGINE_AVAILABLE
        self._view: QWebEngineView | None = None
        self._bridge: _Bridge | None = None
        self._term_ready = not self._use_web
        self._pending: list[str] = []
        self._escape = ""
        self._matches: list[QTextCursor] = []
        self._match_index = -1
        self._find_bar = FindBar("Find in terminal…")
        self._find_bar.changed.connect(self._find_from_start)
        self._find_bar.next_requested.connect(self._find_next)
        self._find_bar.prev_requested.connect(self._find_prev)
        self._find_bar.closed.connect(self._close_find)
        layout.addWidget(self._find_bar)
        self._fallback = QPlainTextEdit()
        # Read-only display; keystrokes go to the PTY (including Backspace).
        self._fallback.setReadOnly(True)
        self._fallback.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._fallback.document().setMaximumBlockCount(10000)
        self._fallback.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._fallback.setStyleSheet(
            "QPlainTextEdit { background: #1e1e1e; color: #ddd; font-family: monospace; }"
        )
        self._fallback.installEventFilter(self)
        self._output_cursor = QTextCursor(self._fallback.document())

        if self._use_web:
            self._view = QWebEngineView(self)
            settings = self._view.settings()
            settings.setAttribute(
                QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
            )
            self._bridge = _Bridge()
            self._bridge.input_received.connect(self.input_ready.emit)
            self._bridge.find_requested.connect(self._open_find)
            self._bridge.search_result.connect(self._on_search_result)
            channel = QWebChannel(self._view.page())
            channel.registerObject("bridge", self._bridge)
            self._view.page().setWebChannel(channel)
            self._view.loadFinished.connect(self._on_load)
            layout.addWidget(self._view)
            self._fallback.hide()
            html = _asset_path("terminal.html")
            self._view.load(QUrl.fromLocalFile(str(html)))
        else:
            layout.addWidget(self._fallback)
            self.ready.emit()

    def set_resize_handler(self, callback: Callable[[int, int], None] | None) -> None:
        """Register a callback invoked with (rows, cols) after fit."""
        self._on_resize = callback
        QTimer.singleShot(0, self._fit)

    def write(self, text: str) -> None:
        """Append PTY output, buffering until the WebEngine terminal is ready."""
        if self._view is not None and not self._term_ready:
            self._pending.append(text)
            return
        self._write_now(text)

    def clear(self) -> None:
        """Clear the display."""
        self._pending.clear()
        if self._view is not None:
            if self._term_ready:
                self._view.page().runJavaScript(
                    "window.termApi && window.termApi.clear()"
                )
            return
        self._fallback.clear()
        self._output_cursor = QTextCursor(self._fallback.document())
        self._escape = ""

    def _write_now(self, text: str) -> None:
        if self._view is not None:
            self._view.page().runJavaScript(
                f"window.termApi && window.termApi.write({json.dumps(text)})"
            )
            return
        # A small line-oriented fallback, not a full ANSI terminal. Preserve CR
        # redraws and erase-line sequences even when split across output chunks.
        bar = self._fallback.verticalScrollBar()
        follow = bar.value() == bar.maximum()
        position = bar.value()
        cursor = self._output_cursor
        for char in text:
            if self._escape:
                self._escape += char
                if self._escape == "\x1b[":
                    continue
                if len(self._escape) > 2 and "@" <= char <= "~":
                    if char == "K":
                        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock,
                                            QTextCursor.MoveMode.KeepAnchor)
                        cursor.removeSelectedText()
                    self._escape = ""
                elif len(self._escape) == 2 and char != "[":
                    self._escape = ""
                continue
            if char == "\x1b":
                self._escape = char
            elif char == "\r":
                cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
            elif char == "\n":
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                cursor.insertBlock()
            elif char == "\b":
                cursor.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
            elif char >= " " or char == "\t":
                if not cursor.atBlockEnd():
                    cursor.movePosition(QTextCursor.MoveOperation.NextCharacter,
                                        QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(char)
        self._fallback.setTextCursor(cursor)
        if follow:
            bar.setValue(bar.maximum())
        else:
            bar.setValue(position)
        if not self._find_bar.isHidden() and self._find_bar.query():
            self._matches = find_text_matches(
                self._fallback.document(),
                self._find_bar.query(),
                self._find_bar.case_sensitive(),
            )
            if self._matches:
                self._match_index = min(max(0, self._match_index), len(self._matches) - 1)
            else:
                self._match_index = -1
            self._apply_fallback_find()

    def focus_terminal(self) -> None:
        """Focus the terminal for keyboard input."""
        if self._view is not None:
            self._view.setFocus()
            self._view.page().runJavaScript(
                "window.termApi && window.termApi.focus()"
            )
        else:
            self._fallback.setFocus()

    def _open_find(self) -> None:
        self._find_bar.open()
        if self._find_bar.query():
            self._find_from_start()

    def _close_find(self) -> None:
        self._matches = []
        self._match_index = -1
        if self._view is not None:
            if self._term_ready:
                self._view.page().runJavaScript(
                    "window.termApi && window.termApi.clearSearch()"
                )
        else:
            self._fallback.setExtraSelections([])
        self._find_bar.set_result(0, 0)
        self.focus_terminal()

    def _find_from_start(self) -> None:
        if self._view is not None:
            self._run_js_search("search")
            return
        query = self._find_bar.query()
        self._matches = (
            find_text_matches(
                self._fallback.document(), query, self._find_bar.case_sensitive()
            )
            if query and not self._find_bar.isHidden()
            else []
        )
        self._match_index = 0 if self._matches else -1
        self._apply_fallback_find()

    def _find_next(self) -> None:
        if self._view is not None:
            self._run_js_search("findNext")
        else:
            self._step_fallback_find(1)

    def _find_prev(self) -> None:
        if self._view is not None:
            self._run_js_search("findPrevious")
        else:
            self._step_fallback_find(-1)

    def _run_js_search(self, method: str) -> None:
        if self._view is None or not self._term_ready:
            return
        query = json.dumps(self._find_bar.query())
        case = "true" if self._find_bar.case_sensitive() else "false"
        self._view.page().runJavaScript(
            f"window.termApi && window.termApi.{method}({query}, {case})"
        )

    def _step_fallback_find(self, delta: int) -> None:
        if self._find_bar.isHidden() or not self._find_bar.query():
            return
        if not self._matches:
            self._find_from_start()
            return
        self._match_index = (self._match_index + delta) % len(self._matches)
        self._apply_fallback_find()

    def _apply_fallback_find(self) -> None:
        apply_text_matches(self._fallback, self._matches, self._match_index)
        self._find_bar.set_result(self._match_index, len(self._matches))

    def _on_search_result(self, index: int, total: int) -> None:
        self._find_bar.set_result(index, total)

    def _on_load(self, ok: bool) -> None:
        if not ok or self._view is None:
            return
        # Expose QWebChannel bridge to window.bridge
        self._view.page().runJavaScript(
            """
            new QWebChannel(qt.webChannelTransport, function(channel) {
              window.bridge = channel.objects.bridge;
            });
            """
        )
        self._term_ready = True
        pending = self._pending
        self._pending = []
        for chunk in pending:
            self._write_now(chunk)
        self.ready.emit()
        self._fit()

    def _fit(self) -> None:
        if self._view is None:
            metrics = self._fallback.fontMetrics()
            viewport = self._fallback.viewport()
            if self._on_resize is not None:
                self._on_resize(
                    max(1, viewport.height() // metrics.lineSpacing()),
                    max(1, viewport.width() // max(1, metrics.horizontalAdvance("M"))),
                )
            return
        if not self._term_ready:
            return
        self._view.page().runJavaScript(
            "window.termApi && (window.termApi.fit(), "
            "[window.termApi.rows(), window.termApi.cols()])",
            self._apply_size,
        )

    def _apply_size(self, size: object) -> None:
        if not isinstance(size, list) or len(size) != 2 or self._on_resize is None:
            return
        rows, cols = size
        if isinstance(rows, int) and isinstance(cols, int):
            self._on_resize(rows, cols)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(50, self._fit)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._fit)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self._fallback and event.type() == QEvent.Type.KeyPress:
            assert isinstance(event, QKeyEvent)
            key = event.key()
            if (
                key == Qt.Key.Key_F
                and event.modifiers()
                & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
                and not event.modifiers() & Qt.KeyboardModifier.AltModifier
            ):
                self._open_find()
                return True
            if key in {Qt.Key.Key_Backspace, Qt.Key.Key_Delete}:
                self.input_ready.emit("\x7f")
                return True
            if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                self.input_ready.emit("\r")
                return True
            text = event.text()
            if text and not event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
            ):
                self.input_ready.emit(text)
                return True
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier and text:
                # Forward Ctrl-C / Ctrl-D style bytes when present.
                self.input_ready.emit(text)
                return True
            return True
        return super().eventFilter(watched, event)


def _asset_path(name: str) -> Path:
    base = Path(__file__).resolve().parent / "assets" / "xterm"
    path = base / name
    if path.is_file():
        return path
    # Installed package fallback
    root = resources.files("uptray.gui.assets.xterm")
    return Path(str(root.joinpath(name)))
