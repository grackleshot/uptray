"""Non-blocking options when a Topgrade run goes quiet."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from uptray.core.topgrade_config import exclude_future_step, exclusion_path
from uptray.gui.style import role_font


class QuietRunBar(QFrame):
    """Silence isn't a prompt. Never write to the PTY from this card."""

    inspect_requested = Signal()
    interrupt_requested = Signal()
    wait_requested = Signal(int)

    def __init__(self, tokens: dict[str, str]) -> None:
        super().__init__()
        self._step = ""
        self.setObjectName("quietRun")
        self.setStyleSheet(
            f"QFrame#quietRun {{ background: {tokens['warning_bg']};"
            f" border-left: 3px solid {tokens['warning']}; border-radius: 6px; }}"
        )
        layout = QVBoxLayout(self)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setFont(role_font(self.title.font(), "title", bold=True))
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        self.inspect = QPushButton("View terminal")
        self.inspect.clicked.connect(self.inspect_requested.emit)
        actions.addWidget(self.inspect)
        wait = QPushButton("Keep waiting")
        menu = QMenu(wait)
        for minutes in (2, 5, 10):
            action = menu.addAction(f"Remind me in {minutes} minutes")
            action.setData(minutes * 60)
        mute = menu.addAction("Until output resumes")
        mute.setData(0)
        menu.triggered.connect(lambda action: self.wait_requested.emit(action.data()))
        wait.setMenu(menu)
        actions.addWidget(wait)
        self.interrupt = QPushButton("Interrupt version check…")
        self.interrupt.clicked.connect(self.interrupt_requested.emit)
        actions.addWidget(self.interrupt)
        self.exclude = QPushButton("Exclude from future runs…")
        self.exclude.clicked.connect(self._exclude)
        actions.addWidget(self.exclude)
        actions.addStretch()
        layout.addLayout(actions)
        self.hide()

    def present(self, step: str, elapsed: str, *, probe: bool) -> None:
        self._step = step
        self.title.setText(f"{step or 'Topgrade'} · no new output for {elapsed}")
        if self.isHidden():
            if probe:
                self.detail.setText(
                    "Antigravity hasn’t returned its version. To move on, interrupt the check "
                    "and choose Skip step if Topgrade asks to retry."
                )
            else:
                self.detail.setText(
                    "This command may still be working. Check the terminal for a question. "
                    "If Topgrade asks to retry, you can choose Skip step."
                )
            self.interrupt.setVisible(probe)
            self.interrupt.setEnabled(True)
            self.exclude.setVisible(exclusion_path(step) is not None)
            self.show()

    def _exclude(self) -> None:
        step = self._step
        path = exclusion_path(step)
        if path is None:
            return
        answer = QMessageBox.question(
            self,
            "Exclude from future runs?",
            f"Exclude {step} from future Topgrade updates, including outside Uptray? "
            "The current run will continue.\n\n"
            f"To undo this change, remove the new file at {path}.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            created = exclude_future_step(step)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save exclusion", str(exc))
            return
        if created is None:
            message = f"{step} is already excluded. Check for a settings warning in this run."
        else:
            message = f"Excluded {step} from future runs. To undo, remove {created}."
        if self.isHidden() or self._step != step:
            QMessageBox.information(self.window(), "Topgrade settings", message)
        else:
            self.detail.setText(message)
            self.exclude.hide()
