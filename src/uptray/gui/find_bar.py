"""Find bar shared by the run log dialog and the terminal display."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QToolButton,
    QWidget,
)

_MATCH = QColor("#ffd54f")
_ACTIVE = QColor("#ff8f00")
_ExtraSelection = QTextEdit.ExtraSelection


class FindBar(QFrame):
    """Line edit, navigation buttons and match count for an in-view search."""

    changed = Signal()
    next_requested = Signal()
    prev_requested = Signal()
    closed = Signal()

    def __init__(self, placeholder: str = "Find…", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setAccessibleName("Find")
        self.edit.setClearButtonEnabled(True)
        self.edit.installEventFilter(self)
        self.edit.textChanged.connect(lambda _text: self.changed.emit())
        layout.addWidget(self.edit, 1)
        self.case_button = QToolButton()
        self.case_button.setText("Aa")
        self.case_button.setCheckable(True)
        self.case_button.setToolTip("Match case")
        self.case_button.setAccessibleName("Match case")
        self.case_button.toggled.connect(lambda _checked: self.changed.emit())
        layout.addWidget(self.case_button)
        self.prev_button = QPushButton("Previous")
        self.prev_button.setToolTip("Previous match (Shift+Enter)")
        self.prev_button.clicked.connect(self.prev_requested.emit)
        layout.addWidget(self.prev_button)
        self.next_button = QPushButton("Next")
        self.next_button.setToolTip("Next match (Enter)")
        self.next_button.clicked.connect(self.next_requested.emit)
        layout.addWidget(self.next_button)
        self.count_label = QLabel()
        self.count_label.setMinimumWidth(64)
        layout.addWidget(self.count_label)
        self.close_button = QPushButton("Close")
        self.close_button.setToolTip("Close find (Esc)")
        self.close_button.clicked.connect(self.close_bar)
        layout.addWidget(self.close_button)
        self.hide()

    def query(self) -> str:
        return self.edit.text()

    def case_sensitive(self) -> bool:
        return self.case_button.isChecked()

    def open(self) -> None:
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def close_bar(self) -> None:
        if self.isHidden():
            return
        self.hide()
        self.closed.emit()

    def set_result(self, index: int, total: int) -> None:
        if not self.query():
            self.count_label.setText("")
        elif total <= 0:
            self.count_label.setText("No matches")
        else:
            self.count_label.setText(f"{max(0, index) + 1} of {total}")

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self.edit and event.type() == QEvent.Type.KeyPress:
            assert isinstance(event, QKeyEvent)
            key = event.key()
            if key == Qt.Key.Key_Escape:
                self.close_bar()
                return True
            if key in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    self.prev_requested.emit()
                else:
                    self.next_requested.emit()
                return True
        return super().eventFilter(watched, event)


def find_text_matches(
    document: QTextDocument, query: str, case_sensitive: bool
) -> list[QTextCursor]:
    """Every non-overlapping match of *query* in *document*, in reading order."""
    if not query:
        return []
    flags = (
        QTextDocument.FindFlag.FindCaseSensitively
        if case_sensitive
        else QTextDocument.FindFlag(0)
    )
    matches: list[QTextCursor] = []
    cursor = QTextCursor(document)
    cursor.movePosition(QTextCursor.MoveOperation.Start)
    while True:
        match = document.find(query, cursor, flags)
        if match.isNull():
            return matches
        matches.append(match)
        cursor = QTextCursor(match)
        cursor.setPosition(match.selectionEnd())


def apply_text_matches(
    edit: QPlainTextEdit | QTextEdit, matches: list[QTextCursor], index: int
) -> None:
    """Highlight all *matches* and make *index* the active one."""
    selections: list[_ExtraSelection] = []
    for position, match in enumerate(matches):
        selection = _ExtraSelection()
        selection.cursor = match
        fmt = QTextCharFormat()
        fmt.setBackground(_ACTIVE if position == index else _MATCH)
        selection.format = fmt
        selections.append(selection)
    edit.setExtraSelections(selections)
    if matches and 0 <= index < len(matches):
        active = matches[index]
        edit.setTextCursor(active)
        edit.ensureCursorVisible()
