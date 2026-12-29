"""Tests for the embedded terminal fallback keyboard path."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402

from uptray.gui import terminal_widget as terminal_mod  # noqa: E402
from uptray.gui.terminal_widget import TerminalWidget  # noqa: E402


def test_fallback_backspace_emits_delete(
    qapp, monkeypatch: pytest.MonkeyPatch  # noqa: ANN001
) -> None:
    monkeypatch.setattr(terminal_mod, "_WEBENGINE_AVAILABLE", False)
    widget = TerminalWidget()
    assert widget._view is None
    captured: list[str] = []
    widget.input_ready.connect(captured.append)

    event = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_Backspace,
        Qt.KeyboardModifier.NoModifier,
    )
    assert widget.eventFilter(widget._fallback, event) is True
    assert captured == ["\x7f"]

    enter = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_Return,
        Qt.KeyboardModifier.NoModifier,
    )
    assert widget.eventFilter(widget._fallback, enter) is True
    assert captured[-1] == "\r"


def test_fallback_redraw_and_resize(qapp, qtbot, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(terminal_mod, "_WEBENGINE_AVAILABLE", False)
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    sizes: list[tuple[int, int]] = []
    widget.set_resize_handler(lambda rows, cols: sizes.append((rows, cols)))
    widget.resize(800, 400)
    widget.show()
    qtbot.waitUntil(lambda: bool(sizes))
    wide = sizes[-1][1]
    widget.write("checking 10%\r\x1b[")
    widget.write("Kchecking 50%\r\nnext")
    assert widget._fallback.toPlainText() == "checking 50%\nnext"
    widget.resize(400, 400)
    qtbot.waitUntil(lambda: sizes[-1][1] < wide)
    assert widget._fallback.lineWrapMode() == widget._fallback.LineWrapMode.NoWrap


def test_fallback_ctrl_f_finds_navigates_and_esc_returns_focus(
    qapp, qtbot, monkeypatch  # noqa: ANN001
) -> None:
    from PySide6.QtTest import QTest

    monkeypatch.setattr(terminal_mod, "_WEBENGINE_AVAILABLE", False)
    widget = TerminalWidget()
    qtbot.addWidget(widget)
    widget.resize(600, 300)
    widget.show()
    widget.write("alpha beta alpha\n")
    assert widget._find_bar.isHidden()

    event = QKeyEvent(
        QKeyEvent.Type.KeyPress,
        Qt.Key.Key_F,
        Qt.KeyboardModifier.ControlModifier,
        "f",
    )
    assert widget.eventFilter(widget._fallback, event) is True
    assert not widget._find_bar.isHidden()
    QTest.keyClicks(widget._find_bar.edit, "alpha")
    assert widget._find_bar.count_label.text() == "1 of 2"
    assert len(widget._fallback.extraSelections()) == 2

    QTest.keyClick(widget._find_bar.edit, Qt.Key.Key_Return)
    assert widget._find_bar.count_label.text() == "2 of 2"
    QTest.keyClick(widget._find_bar.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert widget._find_bar.count_label.text() == "1 of 2"

    QTest.keyClick(widget._find_bar.edit, Qt.Key.Key_Escape)
    assert widget._find_bar.isHidden()
    assert widget.focusWidget() is widget._fallback
    assert widget._fallback.extraSelections() == []
