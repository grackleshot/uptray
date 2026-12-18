"""In-app Topgrade run monitor with Simple and Verbose views."""

from __future__ import annotations

import re
import shutil
import time
from collections import deque
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QFontDatabase,
    QKeyEvent,
    QKeySequence,
    QResizeEvent,
    QShowEvent,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from uptray.core.config import save_run_mode
from uptray.core.logging import get_logger
from uptray.core.notifications import send_message
from uptray.core.run_history import prune_runs
from uptray.core.run_metadata import describe_run_scope, recent_step_medians
from uptray.core.topgrade_config import only_step_for_step
from uptray.core.topgrade_session import (
    AskpassExpired,
    AskpassRequest,
    OutputChunk,
    PagerClosed,
    PagerOpened,
    PromptCleared,
    PromptRequest,
    RetryPrompt,
    SessionFinished,
    SettingsIgnored,
    StepEvent,
    TopgradeSession,
    TranscriptWarning,
    build_diagnose_prompt,
    default_runs_dir,
    strip_ansi,
)
from uptray.gui.diagnose_panel import DiagnosePanel
from uptray.gui.dialog import ReviewLogDialog
from uptray.gui.icons import ICON_LG, ICON_SM, spinner_pixmaps, status_pixmap
from uptray.gui.quiet_run import QuietRunBar
from uptray.gui.run_output import SPINNER_FRAMES, OutputActivity, RunOutput
from uptray.gui.run_prompt_bar import build_prompt_bar
from uptray.gui.run_simple_page import build_simple_page
from uptray.gui.style import (
    apply_theme,
    colors,
    restore_window_state,
    role_font,
    save_window_state,
    set_danger,
    set_plain,
    set_primary,
    tag_card,
)
from uptray.gui.task_progress import TaskProgress
from uptray.gui.terminal_widget import TerminalWidget

if TYPE_CHECKING:
    from collections.abc import Callable

    from uptray.core.models import Config

_log = get_logger("run_window")

SILENCE_HINT_S = 120
SILENCE_ALERT_S = 5 * 60
_COMPACT_WIDTH = 750
_ACTIVITY_LINES = 6
_ACTIVITY_CHARS = 1000
_PERCENTAGE = re.compile(r"(?<![\d.])(100|[1-9]?\d)(?:\.\d+)?\s*%")
_STEP_SEPARATOR = re.compile(r"^(?:─{2,}|―{2,}|-{3,})")
# What a line may be made of and still say nothing: a percentage, a bar of
# hashes or dashes, or punctuation.
_FILLER = re.compile(
    rf"{_PERCENTAGE.pattern}|[#=*_.]{{2,}}|-{{2,}}|[\s()\[\]<>|/\\+:,~─]+"
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
# Two or more spaces inside a line: it was laid out in columns.
_COLUMNS = re.compile(r"\S {2,}\S")


def _informative(line: str) -> str:
    """Return the line when it says something, or "" when it is only a progress indicator.

    A bare "43%", a bar of hashes or a step's heading is no news.
    """
    stripped = line.strip()
    if not stripped.strip(SPINNER_FRAMES) or _STEP_SEPARATOR.match(stripped):
        return ""
    remainder = _FILLER.sub("", stripped)
    return "" if not remainder or remainder.isdigit() else stripped


def _is_columnar(line: str) -> bool:
    """Tell whether a line comes in columns, which only a monospace font keeps aligned."""
    return any(_COLUMNS.search(part) for part in line.split("\n"))


# A yes/no prompt's bracket, the keys a menu advertises, and the word it gives a key.
_YES_NO = re.compile(r"\[([^\]/]*)/([^\]]*)\]")
_MENU_KEYS = re.compile(r"\[((?:\w/)+\w+)\]")
_DEFAULT = re.compile(r"default\s*=\s*([^)\s]+)")


def _default_yes(question: str) -> bool:
    """Tell whether the capital in a yes/no prompt, the answer Enter gives, is the yes."""
    match = _YES_NO.search(question)
    if match is None:
        return False
    return "Y" in match.group(1) and "N" not in match.group(2)


def _advertised_default(question: str) -> str | None:
    """The answer a prompt says Enter sends, as pacman's "(default=1)" does."""
    match = _DEFAULT.search(question)
    return match.group(1) if match else None


def _menu_keys(question: str) -> list[str]:
    """The keys a menu prompt advertises, as pacdiff's "[v/m/s/r/o/q]" does."""
    match = _MENU_KEYS.search(question)
    return match.group(1).split("/") if match else []


def _key_label(question: str, key: str) -> str:
    """Name a key with the word the prompt itself gave it: "(V)iew" names v "View".

    When the prompt gives no word, the key's letter is all that can honestly be said.
    """
    match = re.search(rf"\(({re.escape(key)})\)\s*([^,:]+)", question, re.IGNORECASE)
    return key.upper() + match.group(2).strip() if match else key.upper()


_STEP_STATUS: dict[str, tuple[str, str]] = {
    "pending": ("pending", "Waiting"),
    "running": ("running", "Running…"),
    "ended": ("completed", "Completed"),
    "succeeded": ("done", "Succeeded"),
    "failed": ("failed", "Failed"),
    "skipped": ("skipped", "Skipped"),
}


def _format_elapsed(seconds: int) -> str:
    minutes, secs = divmod(max(0, seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _duration_label(seconds: float, *, approximate: bool = False) -> str:
    minutes, secs = divmod(round(seconds), 60)
    if not minutes:
        return f"{secs}s"
    if approximate:
        return f"{round(seconds / 60)} min"
    return f"{minutes}m {secs:02d}s"


def _bounded(text: str, limit: int) -> str:
    """Keep the end of a very long line, where the result often appears."""
    if len(text) <= limit:
        return text
    half = (limit - 1) // 2
    return f"{text[:half]}…{text[-half:]}"


class RunWindow(QMainWindow):
    """Non-modal window that hosts a live Topgrade session."""

    finished = Signal(int)
    session_event = Signal(object)
    monitor_status_changed = Signal(str)
    closed = Signal()  # really closed, not hidden while a run continues

    # Built by run_simple_page and run_prompt_bar.
    _activity: QPlainTextEdit
    _prompt_bar: QFrame
    _prompt_label: QLabel
    _prompt_detail: QLabel
    _prompt_keys_row: QHBoxLayout
    _prompt_hint: QLabel
    _btn_prompt_yes: QPushButton
    _btn_prompt_no: QPushButton
    _btn_prompt_term: QPushButton
    _prompt_input: QLineEdit
    _btn_prompt_send: QPushButton
    _btn_prompt_cancel: QPushButton
    _btn_retry: QPushButton
    _btn_skip: QPushButton
    _btn_retry_more: QPushButton
    _btn_pager_read: QPushButton
    _btn_pager_close: QPushButton

    def __init__(
        self,
        cfg: Config,
        *,
        extra_args: list[str] | None = None,
        command: list[str] | None = None,
        title: str | None = None,
        on_finished: Callable[[int], None] | None = None,
        on_run_for_real: Callable[[], None] | None = None,
        runs_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        apply_theme(self)
        self._cfg = cfg
        self._runs_dir = runs_dir if runs_dir is not None else default_runs_dir()
        self._base_extra_args = list(extra_args or [])
        self._extra_args = list(self._base_extra_args)
        self._command_override = command
        self._on_finished = on_finished
        self._on_run_for_real = on_run_for_real
        self._scope = describe_run_scope(self._extra_args)
        self._is_dry_run = self._scope.startswith("Preview")
        self._last_output = time.monotonic()
        self._remind_at = 0.0
        self._probe_pid: int | None = None
        self._output_activity = OutputActivity()
        self._output = RunOutput()
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.timeout.connect(self._flush_output)
        self._session: TopgradeSession | None = None
        self._steps: dict[str, StepEvent] = {}
        self._step_order: list[str] = []
        self._step_items: dict[str, QListWidgetItem] = {}
        self._current_step: str | None = None
        self._step_started = 0.0
        self._medians: dict[str, float] = {}
        self._failed_step: str | None = None
        self._failed_steps: list[str] = []
        self._failure_excerpt = ""
        self._retry_step: str | None = None
        self._returncode: int | None = None
        self._log_path: Path | None = None
        self._elapsed = 0
        self._started_at: float | None = None
        # Oldest first, like the Verbose terminal; _render_activity writes them in order.
        self._activity_lines: deque[tuple[str, str, str]] = deque(maxlen=_ACTIVITY_LINES)
        self._mono_format = QTextCharFormat()
        self._mono_format.setFontFamilies(
            [QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()]
        )
        self._pty_prompt: PromptRequest | RetryPrompt | None = None
        self._prompt_key_buttons: list[QPushButton] = []
        self._announced_pty_prompt = False
        # A page viewer a command opened (less, ...): the run waits for the reader.
        self._pager: str | None = None
        self._pager_announced = False
        self._pager_close_sent_at: float | None = None
        # Wakes the close button again if the viewer did not go; owned by the window.
        self._pager_close_timer = QTimer(self)
        self._pager_close_timer.setSingleShot(True)
        self._pager_close_timer.timeout.connect(self._render_decision)
        self._askpass_requests: deque[AskpassRequest] = deque()
        self._prompt_in_terminal = False
        self._run_warnings: list[str] = []
        self._transcript_incomplete = False
        self._state_kind: str | None = None
        self._monitor_status = "Preparing preview" if self._is_dry_run else "Preparing update"
        self._quitting = False
        self._cancelling = False
        self._background_notice_sent = False
        self._task_progress = TaskProgress()
        self._terminal_size = (24, 80)
        self._steps_requested: bool | None = None
        self._spin_frame = 0
        # Percentages reported by the running step (see _track_percentage).
        self._percent_step: str | None = None
        self._percent_prev = 0
        self._percent_run = 0
        self._percent_value: int | None = None
        # Diagnose is offered only after a run has failed.
        self._diagnosable = False

        self.setWindowTitle(title or "Uptray — Run")
        self.setMinimumSize(640, 480)
        self.resize(1000, 700)
        self.session_event.connect(self._on_session_event)

        tokens = colors()
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        layout.addLayout(self._build_status(tokens))

        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setTextVisible(False)
        self._progress.setToolTip(
            "Progress of the current operation when reported. Overall run total is unknown."
        )
        self._progress.setFixedHeight(8)
        layout.addWidget(self._progress)

        self._warning_label = QLabel()
        self._warning_label.setTextFormat(Qt.TextFormat.PlainText)
        self._warning_label.setWordWrap(True)
        self._warning_label.setStyleSheet(
            f"background: {tokens['warning_bg']}; color: {tokens['text']};"
            f"border-left: 3px solid {tokens['warning']}; border-radius: 4px; padding: 6px 8px;"
        )
        self._warning_label.hide()
        layout.addWidget(self._warning_label)

        self._failure_card = self._build_failure_card(tokens)
        layout.addWidget(self._failure_card)

        self._quiet = QuietRunBar(tokens)
        self._quiet.inspect_requested.connect(lambda: self._set_mode("verbose"))
        self._quiet.wait_requested.connect(self._snooze_quiet)
        self._quiet.interrupt_requested.connect(self._interrupt_probe)
        layout.addWidget(self._quiet)

        body = self._build_body(tokens)
        self._mono_format.setFontPointSize(self._activity.font().pointSizeF())
        self._diagnose = DiagnosePanel(cfg, self._runs_dir, self._diagnose_prompt)
        self._splitter = QSplitter(Qt.Orientation.Vertical)
        self._splitter.addWidget(body)
        self._splitter.addWidget(self._diagnose)
        self._splitter.setCollapsible(0, False)
        self._splitter.setCollapsible(1, True)
        self._splitter.setSizes([1000, 0])
        layout.addWidget(self._splitter, 1)
        layout.addLayout(self._build_footer(tokens))
        restore_window_state(self, "run_window", self._body)
        self._refresh_step_list_visibility()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._spin_timer = QTimer(self)
        self._spin_timer.timeout.connect(self._advance_spinner)
        self._set_mode(cfg.run_mode if cfg.run_mode in {"simple", "verbose"} else "simple")
        QTimer.singleShot(0, self._start)

    def _build_toolbar(self, tokens: dict[str, str]) -> QHBoxLayout:
        """The view controls, shown at the right of the status row."""
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self._btn_steps = QPushButton("Steps")
        self._btn_steps.setCheckable(True)
        self._btn_steps.setToolTip("Show or hide the steps list")
        self._btn_steps.clicked.connect(self._show_steps)
        toolbar.addWidget(self._btn_steps)
        self._btn_review = QPushButton("Review log")
        self._btn_review.clicked.connect(self._review_log)
        toolbar.addWidget(self._btn_review)
        self._btn_diagnose = QPushButton("Diagnose")
        self._btn_diagnose.setToolTip("Start an AI agent on the failed run's transcript")
        self._btn_diagnose.clicked.connect(self._toggle_diagnose)
        # Hidden until a run has failed (see _refresh_diagnose_visibility).
        self._btn_diagnose.hide()
        toolbar.addWidget(self._btn_diagnose)

        self._mode_simple = QPushButton("Simple")
        self._mode_simple.setCheckable(True)
        self._mode_verbose = QPushButton("Verbose")
        self._mode_verbose.setCheckable(True)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self._mode_simple)
        self._mode_group.addButton(self._mode_verbose)
        self._mode_simple.clicked.connect(lambda: self._set_mode("simple"))
        self._mode_verbose.clicked.connect(lambda: self._set_mode("verbose"))
        self._mode_simple.setShortcut(QKeySequence("Ctrl+1"))
        self._mode_verbose.setShortcut(QKeySequence("Ctrl+2"))
        mode_frame = QFrame()
        mode_frame.setObjectName("runModes")
        mode_frame.setStyleSheet(
            f"QFrame#runModes {{ background: {tokens['card2']};"
            f" border: 1px solid {tokens['control_border']}; border-radius: 8px; }}"
            "QFrame#runModes QPushButton { background: transparent;"
            " border: 1px solid transparent; padding: 4px 11px; }"
            # The chosen segment is a state, so its edge must stand out from the track.
            f"QFrame#runModes QPushButton:checked {{ background: {tokens['card']};"
            f" border-color: {tokens['muted']}; color: {tokens['text']}; }}"
            f"QFrame#runModes QPushButton:focus {{ border-color: {tokens['accent']}; }}"
        )
        modes = QHBoxLayout(mode_frame)
        modes.setContentsMargins(3, 3, 3, 3)
        modes.setSpacing(2)
        modes.addWidget(self._mode_simple)
        modes.addWidget(self._mode_verbose)
        mode_frame.setToolTip("Simple activity view (Ctrl+1) or interactive terminal (Ctrl+2)")
        toolbar.addWidget(mode_frame)
        return toolbar

    def _build_status(self, tokens: dict[str, str]) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)
        self._state_icon = QLabel()
        self._state_icon.setFixedSize(ICON_LG, ICON_LG)
        self._state_icon.setPixmap(status_pixmap("pending", ICON_LG))
        header.addWidget(self._state_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        state_box = QVBoxLayout()
        state_box.setSpacing(2)
        self._state_label = QLabel(self._monitor_status)
        self._state_label.setTextFormat(Qt.TextFormat.PlainText)
        self._state_label.setWordWrap(True)
        self._state_label.setFont(role_font(self._state_label.font(), "display", bold=True))
        self._subtitle_label = QLabel("Starting Topgrade…")
        self._subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self._subtitle_label.setWordWrap(True)
        self._subtitle_label.setStyleSheet(f"color: {tokens['muted']};")
        state_box.addWidget(self._state_label)
        state_box.addWidget(self._subtitle_label)
        header.addLayout(state_box, 1)

        # The toolbar sits at the right of the status, above the elapsed time,
        # so the state is the first thing the eye meets.
        side = QVBoxLayout()
        side.setSpacing(6)
        side.addLayout(self._build_toolbar(tokens))
        elapsed = QVBoxLayout()
        elapsed.setSpacing(1)
        elapsed_title = QLabel("Elapsed time")
        elapsed_title.setStyleSheet(f"color: {tokens['muted']};")
        elapsed_title.setAlignment(Qt.AlignmentFlag.AlignRight)
        elapsed.addWidget(elapsed_title)
        self._elapsed_label = QLabel("0:00")
        self._elapsed_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._elapsed_label.setAccessibleName("Elapsed time")
        self._elapsed_label.setFont(role_font(self._elapsed_label.font(), "title", bold=True))
        elapsed.addWidget(self._elapsed_label)
        side.addLayout(elapsed)
        header.addLayout(side)
        return header

    def _build_body(self, tokens: dict[str, str]) -> QSplitter:
        self._body = body = QSplitter(Qt.Orientation.Horizontal)

        self._steps_panel = QFrame()
        tag_card(self._steps_panel)
        self._steps_panel.setMinimumWidth(148)
        steps_layout = QVBoxLayout(self._steps_panel)
        steps_layout.setContentsMargins(9, 10, 9, 8)
        steps_layout.setSpacing(5)
        heading = QLabel("Steps")
        heading.setFont(role_font(heading.font(), "title", bold=True))
        steps_layout.addWidget(heading)
        self._step_list = QListWidget()
        self._step_list.setAccessibleName("Topgrade steps")
        self._step_list.setIconSize(QSize(ICON_SM, ICON_SM))
        self._step_list.setWordWrap(True)
        self._step_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._step_list.setStyleSheet(
            # The transparent border holds the ring's room; the items give it back.
            f"QListWidget {{ background: transparent; border: 2px solid transparent; padding: 0; }}"
            f"QListWidget:focus {{ border-color: {tokens['accent']}; }}"
            "QListWidget::item { padding: 3px 1px; border-radius: 4px; }"
        )
        steps_layout.addWidget(self._step_list)
        body.addWidget(self._steps_panel)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)
        right_layout.addWidget(build_prompt_bar(self, tokens))
        self._stack = QStackedWidget()
        self._stack.addWidget(build_simple_page(self, tokens))
        self._term = TerminalWidget()
        self._term.input_ready.connect(self._terminal_input)
        self._term.set_resize_handler(self._on_term_resize)
        self._stack.addWidget(self._term)
        right_layout.addWidget(self._stack, 1)
        body.addWidget(right)
        body.setCollapsible(0, False)
        body.setCollapsible(1, False)
        body.setStretchFactor(1, 1)
        body.setSizes([200, 780])
        return body

    def _build_footer(self, tokens: dict[str, str]) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(8)
        # Stop keeps the far left and Close the far right in every state, so
        # neither changes meaning or place while the window is used.
        self._btn_cancel = QPushButton(self._stop_text)
        set_danger(self._btn_cancel)
        self._btn_cancel.clicked.connect(self._cancel)
        footer.addWidget(self._btn_cancel)
        scope = QLabel(f"Scope · {_bounded(self._scope, 120)}")
        scope.setToolTip(self._scope)
        scope.setTextFormat(Qt.TextFormat.PlainText)
        scope.setWordWrap(True)
        scope.setStyleSheet(f"color: {tokens['muted']};")
        scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(scope, 1)
        self._scope_label = scope
        self._btn_try_again = QPushButton("Try again")
        set_primary(self._btn_try_again)
        self._btn_try_again.clicked.connect(self._try_again)
        self._btn_try_again.hide()
        footer.addWidget(self._btn_try_again)
        self._btn_run_real = QPushButton("Update now")
        self._btn_run_real.setToolTip("Apply the updates this preview listed")
        self._btn_run_real.clicked.connect(self._run_for_real)
        self._btn_run_real.hide()
        set_primary(self._btn_run_real)
        footer.addWidget(self._btn_run_real)
        self._btn_hide = QPushButton("Hide to tray")
        self._btn_hide.clicked.connect(self.close)
        footer.addWidget(self._btn_hide)
        self._btn_close = QPushButton("Close")
        self._btn_close.clicked.connect(self.close)
        footer.addWidget(self._btn_close)
        # While the run is active the window can only be hidden; see closeEvent.
        self._btn_close.setEnabled(False)
        return footer

    def _build_failure_card(self, tokens: dict[str, str]) -> QFrame:
        card = QFrame()
        card.setProperty("card", True)
        card.setStyleSheet(
            f"QFrame {{ background: {tokens['warning_bg']};"
            f" border: 1px solid {tokens['warning']}; border-radius: 8px; }}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        title = QLabel("Failure summary")
        title.setFont(role_font(title.font(), "title", bold=True))
        layout.addWidget(title)
        self._failure_summary = QLabel()
        self._failure_summary.setTextFormat(Qt.TextFormat.PlainText)
        self._failure_summary.setWordWrap(True)
        self._failure_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._failure_summary)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._btn_copy_diagnostics = QPushButton("Copy diagnostics")
        self._btn_copy_diagnostics.clicked.connect(self._copy_diagnostics)
        actions.addWidget(self._btn_copy_diagnostics)
        self._btn_retry_failed = QPushButton("Retry failed step only")
        self._btn_retry_failed.clicked.connect(self._retry_failed_step)
        actions.addWidget(self._btn_retry_failed)
        actions.addStretch(1)
        layout.addLayout(actions)
        card.hide()
        return card

    @property
    def _stop_text(self) -> str:
        return "Stop preview" if self._is_dry_run else "Stop update"

    @property
    def is_active(self) -> bool:
        """True from launch scheduling until the monitor receives the outcome."""
        return self._returncode is None and not self._quitting

    @property
    def is_dry_run(self) -> bool:
        """True when this window is showing a preview rather than an update."""
        return self._is_dry_run

    @property
    def monitor_status(self) -> str:
        """Compact description for the tray while the monitor is running."""
        return self._monitor_status

    @property
    def _decision(self) -> AskpassRequest | PromptRequest | RetryPrompt | None:
        return self._askpass_requests[0] if self._askpass_requests else self._pty_prompt

    @property
    def _blocked(self) -> bool:
        """A question, a password or an open page viewer has the run waiting on the user."""
        return self._decision is not None or self._pager is not None

    def _show_steps(self, visible: bool) -> None:
        self._steps_requested = visible
        self._refresh_step_list_visibility()

    def _refresh_step_list_visibility(self) -> None:
        visible = self._steps_requested
        if visible is None:
            visible = self.width() >= _COMPACT_WIDTH
        self._steps_panel.setVisible(visible)
        self._btn_steps.setChecked(visible)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_steps_panel"):
            self._refresh_step_list_visibility()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self.focus_pending_input()

    def _set_mode(self, mode: str) -> None:
        simple = mode != "verbose"
        self._mode_simple.setChecked(simple)
        self._mode_verbose.setChecked(not simple)
        self._stack.setCurrentIndex(0 if simple else 1)
        self._quiet.inspect.setVisible(simple)
        if self._cfg.run_mode != mode:
            self._cfg.run_mode = mode
            try:
                # Reload-from-disk so we do not clobber newer tray settings.
                self._cfg = save_run_mode(mode)
            except (OSError, ValueError) as exc:
                _log.warning("Could not save run_mode: %s", exc)
        if simple:
            if self._prompt_in_terminal:
                self._prompt_in_terminal = False
                self._render_decision()
            self.focus_pending_input()
        else:
            self._term.focus_terminal()
        if self._pager is not None:
            self._render_decision()  # the bar offers the terminal only while it is hidden

    def _start(self) -> None:
        if not self.is_active:
            return
        if self._command_override is not None:
            command = list(self._command_override)
        else:
            topgrade = shutil.which("topgrade")
            if topgrade is None:
                self._startup_failed("Topgrade was not found. Install it, then try again.", 127)
                return
            command = [topgrade, *self._extra_args]

        self._medians = recent_step_medians(self._runs_dir, self._scope)
        self._output_activity = OutputActivity()
        self._output = RunOutput()
        self._record_output()
        self._started_at = self._last_output
        self._refresh_subtitle()
        try:
            self._session = TopgradeSession(
                command,
                runs_dir=self._runs_dir,
                extra_args=self._extra_args,
                on_event=self.session_event.emit,
            )
            self._log_path = self._session.log_path
            self._session.resize(*self._terminal_size)
            self._session.start()
        except (OSError, ValueError) as exc:
            if self._session is not None:
                self._session.close()
                self._session = None
            self._startup_failed(str(exc), 126)
            return
        self._timer.start(1000)
        self._spin_timer.start(120)

    def _startup_failed(self, message: str, code: int) -> None:
        self._returncode = code
        self._progress.hide()
        self._failure_card.hide()
        self._set_stopped_controls()
        self._btn_try_again.show()
        self._set_state("failed", "Could not start", _bounded(message, 240))
        self._subtitle_label.setToolTip(message)
        self._notify_if_unseen("Could not start Topgrade", f"{message}\n{self._scope}")
        self._emit_finished(code)

    def _advance_spinner(self) -> None:
        if not self.is_active:
            self._spin_timer.stop()
            return
        if self._state_kind != "running":
            return
        frames = spinner_pixmaps(ICON_LG)
        self._spin_frame = (self._spin_frame + 1) % len(frames)
        self._state_icon.setPixmap(frames[self._spin_frame])
        item = self._step_items.get(self._current_step or "")
        if item is not None:
            item.setIcon(spinner_pixmaps(ICON_SM)[self._spin_frame])

    def _refresh_scope(self) -> None:
        self._scope = describe_run_scope(self._extra_args)
        self._is_dry_run = self._scope.startswith("Preview")
        self._scope_label.setText(f"Scope · {_bounded(self._scope, 120)}")
        self._scope_label.setToolTip(self._scope)

    def _try_again(self) -> None:
        """Reset the monitor before starting a fresh run with the original scope."""
        if self.is_active:
            return
        self._extra_args = list(self._base_extra_args)
        self._refresh_scope()
        self._restart()

    def _retry_failed_step(self) -> None:
        if self.is_active or self._retry_step is None:
            return
        dry_run = self._is_dry_run
        self._extra_args = ["--only", self._retry_step]
        if dry_run:
            self._extra_args.append("--dry-run")
        self._refresh_scope()
        self._restart()

    def _restart(self) -> None:
        """Clear the previous run's state and start the configured command again."""
        self._btn_try_again.hide()
        self._btn_run_real.hide()
        self._failure_card.hide()
        self._failure_excerpt = ""
        self._retry_step = None
        self._failed_steps.clear()
        self._run_warnings.clear()
        self._transcript_incomplete = False
        self._warning_label.hide()
        self._subtitle_label.setToolTip("")
        self._btn_try_again.setDefault(False)
        self._btn_close.setDefault(False)
        self._btn_cancel.setText(self._stop_text)
        set_danger(self._btn_cancel)
        self._btn_cancel.setEnabled(True)
        self._btn_cancel.show()
        self._btn_hide.show()
        self._btn_close.setEnabled(False)
        self._returncode = None
        self._session = None
        self._log_path = None
        self._failed_step = None
        self._current_step = None
        self._percent_step = None
        self._percent_run = 0
        self._percent_value = None
        self._diagnosable = False
        self._pager = None
        self._pager_announced = False
        self._refresh_diagnose_visibility()
        self._steps.clear()
        self._step_order.clear()
        self._step_items.clear()
        self._step_list.clear()
        self._activity_lines.clear()
        self._activity.clear()
        self._term.clear()
        self._elapsed = 0
        self._started_at = None
        self._update_elapsed()
        self._cancelling = False
        self._background_notice_sent = False
        self._progress.setRange(0, 0)
        self._progress.show()
        self._spin_frame = 0
        self._start()

    def _tick(self) -> None:
        self._update_elapsed()
        if not self.is_active or self._blocked or self._cancelling:
            return
        self._refresh_subtitle()
        now = time.monotonic()
        silent = int(now - self._last_output)
        if silent < SILENCE_ALERT_S or now < self._remind_at:
            return
        step = self._current_step or ""
        first = self._quiet.isHidden()
        if first and self._session is not None:
            self._probe_pid = self._session.version_probe()
        if self._probe_pid is not None:
            step = "Antigravity extensions"
        self._quiet.present(
            _bounded(step, 100), _format_elapsed(silent), probe=self._probe_pid is not None
        )
        if first:
            self._refresh_subtitle()
            self._notify_if_unseen("Check on Topgrade", self._quiet.title.text())
            self._request_attention()

    def _snooze_quiet(self, seconds: int) -> None:
        if self._quiet.isHidden():
            return
        self._remind_at = time.monotonic() + seconds if seconds else float("inf")
        self._quiet.hide()
        self._refresh_subtitle()

    def _interrupt_probe(self) -> None:
        session, pid = self._session, self._probe_pid
        if session is None or pid is None or self._quiet.isHidden():
            return
        answer = QMessageBox.question(
            self, "Interrupt Antigravity’s version check?",
            "This may close the Antigravity window opened by the check. "
            "Topgrade may mark this step as failed. If it asks to retry, "
            "choose Skip step to continue the update.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if (
            answer != QMessageBox.StandardButton.Yes or self._quiet.isHidden()
            or self._session is not session or self._probe_pid != pid
            or not self.is_active or self._blocked or self._cancelling
        ):
            return
        if session.version_probe(interrupt_pid=pid) is None:
            self._quiet.detail.setText("Could not verify the same check. Nothing was interrupted.")
        else:
            self._quiet.detail.setText("Interrupt sent. Choose Skip step if asked to retry.")
        self._quiet.interrupt.setEnabled(False)

    def _record_output(self) -> None:
        self._last_output = time.monotonic()
        self._remind_at = 0.0
        self._probe_pid = None
        if not self._quiet.isHidden():
            self._quiet.hide()

    def _flush_output(self) -> None:
        self._flush_timer.stop()
        if self._output.pending:
            self._term.write(self._output.flush())

    def _update_elapsed(self) -> None:
        if self._started_at is not None:
            self._elapsed = int(time.monotonic() - self._started_at)
        self._elapsed_label.setText(_format_elapsed(self._elapsed))

    def _set_state(
        self,
        kind: str,
        title: str,
        detail: str,
        *,
        status: str | None = None,
        window: str | None = None,
    ) -> None:
        if kind != self._state_kind:
            self._state_kind = kind
            self._state_icon.setPixmap(status_pixmap(kind, ICON_LG))
        if title != self._state_label.text():
            self._state_label.setText(title)
        if detail != self._subtitle_label.text():
            self._subtitle_label.setText(detail)
            self._subtitle_label.setVisible(bool(detail))
        # The window title names the state first, so a window behind others can
        # be found by it in the taskbar: "Needs your answer — Uptray".
        window_title = f"{window or title} — Uptray"
        if window_title != self.windowTitle():
            self.setWindowTitle(window_title)
        compact = _bounded(status or title, 90)
        if compact != self._monitor_status:
            self._monitor_status = compact
            self.monitor_status_changed.emit(compact)

    def _step_counts(self) -> str:
        """Count finished steps even while Topgrade still owes us their results.

        There is no known total, so the counts are what can honestly be said.
        While the first step is the whole story, the subtitle says less.
        """
        states = [event.status for event in self._steps.values()]
        completed = states.count("ended") + states.count("succeeded")
        running = states.count("running")
        failed = states.count("failed")
        if not (completed or failed) and running == 1:
            return ""
        parts = []
        if completed:
            parts.append(f"{completed} completed")
        parts.append(f"{running} running" if running else "none running")
        if failed:
            parts.append(f"{failed} failed")
        return " · ".join(parts)

    def _refresh_subtitle(self) -> None:
        if not self.is_active or self._cancelling or self._blocked:
            return
        run_title = "Previewing changes" if self._is_dry_run else "Updating your computer"
        title = f"{run_title}…" if not self._is_dry_run else run_title
        status = "Previewing changes" if self._is_dry_run else "Updating"
        detail = "Starting Topgrade…" if not self._step_order else "Running Topgrade…"
        remaining = sum(
            seconds for name, seconds in self._medians.items() if name not in self._steps
        )
        if self._current_step is not None:
            step = _bounded(self._current_step, 100)
            ordinal = self._step_order.index(self._current_step) + 1
            status = f"{status} · {step}"
            counts = self._step_counts()
            if self._is_dry_run:
                detail = f"Step {ordinal} · {step}" + (f" · {counts}" if counts else "")
            else:
                title, detail = step, f"Step {ordinal} · {counts or 'In progress'}"
            elapsed = time.monotonic() - self._step_started
            expected = self._medians.get(self._current_step)
            if expected is not None:
                remaining += max(0, expected - elapsed)
                if elapsed >= max(expected * 2, expected + 10):
                    usual = _duration_label(expected)
                    detail += f" · usually {usual}, now {_duration_label(elapsed)}"
            silent = int(time.monotonic() - self._last_output)
            if silent >= SILENCE_HINT_S and self._quiet.isHidden():
                detail += f" · no new output for {_format_elapsed(silent)}"
        if remaining > 0:
            estimate = f"about {_duration_label(max(1, remaining), approximate=True)} left"
            detail += f" · {estimate}"
            status = f"{status[:60]} · {estimate}"
        self._set_state("running", title, detail, status=status, window=run_title)

    def _track_percentage(self, event: StepEvent) -> None:
        """Follow the running step's percentages so the bar only shows real progress.

        Every output line of a running step arrives here. A percentage counts
        only at the end of its line, where progress indicators put it, and it
        drives the bar once two in a row have not gone down: a real indicator
        redraws, a stray figure inside a sentence does not. It is never shown
        at 100: one finished file says nothing about what is left, and the
        longest steps print one per downloaded file.
        """
        if event.status != "running":
            return
        line = event.latest_line.strip()
        matches = list(_PERCENTAGE.finditer(line))
        if not matches or matches[-1].end() != len(line):
            self._percent_value = None
            return
        value = int(matches[-1].group(1))
        if event.name != self._percent_step or value < self._percent_prev:
            self._percent_step, self._percent_run = event.name, 0
        self._percent_prev = value
        self._percent_run += 1
        self._percent_value = value if self._percent_run >= 2 and value < 100 else None

    def _refresh_progress(self) -> None:
        """Show current-operation percentages and pause progress while blocked."""
        if not self.is_active:
            return
        if self._blocked or self._cancelling:
            self._progress.hide()
            self._task_progress.update(None)
            return
        self._progress.show()
        percentage = self._percent_value if self._percent_step == self._current_step else None
        if percentage is None:
            self._progress.setRange(0, 0)
            self._task_progress.update(None)
        else:
            self._progress.setRange(0, 100)
            self._progress.setValue(percentage)
            self._task_progress.update(percentage / 100)

    def _on_session_event(self, event: object) -> None:
        if self._quitting:
            return
        if isinstance(event, OutputChunk):
            if event.text:
                if self._output_activity.feed(event.text):
                    self._record_output()
                text = self._output.feed(event.text)
                if text:
                    self._term.write(text)
                if self._output.pending:
                    self._flush_timer.start(150)
        elif isinstance(event, StepEvent):
            self._apply_step(event)
        elif isinstance(event, (RetryPrompt, PromptRequest)):
            self._handle_pty_prompt(event)
        elif isinstance(event, AskpassRequest):
            self._handle_askpass(event)
        elif isinstance(event, AskpassExpired):
            self._expire_askpass(event.request_id)
        elif isinstance(event, PromptCleared):
            if isinstance(self._pty_prompt, PromptRequest):
                self._clear_pty_prompt()
        elif isinstance(event, PagerOpened):
            self._handle_pager(event)
        elif isinstance(event, PagerClosed):
            self._close_pager_view()
        elif isinstance(event, SettingsIgnored):
            self._show_run_warning(
                f"Topgrade could not read its settings file {event.path} ({event.reason}) "
                "and is running with its default settings. Fix the file, then try again."
            )
        elif isinstance(event, TranscriptWarning):
            self._transcript_incomplete |= event.transcript_incomplete
            self._show_run_warning(event.message)
        elif isinstance(event, SessionFinished):
            self._finish(event)

    def _apply_step(self, event: StepEvent) -> None:
        if self._returncode is not None:
            return
        prior = self._steps.get(event.name)
        # A parsed line repeats bytes already checked in OutputChunk. Only a
        # step transition supplies independent evidence of progress.
        if prior is None or prior.status != event.status:
            self._record_output()
        self._track_percentage(event)
        if prior is None:
            self._step_order.append(event.name)
        self._steps[event.name] = event
        if event.status == "running":
            if self._current_step != event.name:
                self._step_started = self._last_output
            self._current_step = event.name
        elif self._current_step == event.name:
            self._current_step = None
        if event.status == "failed":
            self._failed_step = event.name

        self._update_step_item(event.name)
        self._record_activity(event, prior)
        self._refresh_progress()
        self._refresh_subtitle()

    def _record_activity(self, event: StepEvent, prior: StepEvent | None) -> None:
        if (
            event.status == "running"
            and (prior is None or prior.status != "running")
            and (not event.latest_line or _STEP_SEPARATOR.match(event.latest_line))
        ):
            text = f"Started {event.name}"
        elif event.status == "ended":
            text = f"{event.name} completed"
        elif event.status == "succeeded":
            text = f"{event.name} succeeded"
        elif event.status == "skipped":
            text = f"{event.name} skipped"
        elif event.status == "failed":
            text = f"{event.name} failed" + (f": {event.reason}" if event.reason else "")
        else:
            text = event.reason or _informative(event.latest_line)
        if not text:
            return
        text = _bounded(text, _ACTIVITY_CHARS)
        latest = next(
            (line for _, step, line in reversed(self._activity_lines) if step == event.name), None
        )
        if text == latest:  # also the Summary repeating a failure already shown
            return
        if self._activity_lines:
            _, step, previous = self._activity_lines[-1]
            # A failure report grows a line at a time: keep only its latest form.
            growing_failure = event.status == "failed" and prior is not None and (
                prior.status == "failed"
            )
            if step == event.name and (
                growing_failure
                # A progress line of the same shape as the one before it is that
                # line moved on: files, sizes and percentages change, the line does not.
                or (
                    _PERCENTAGE.search(text)
                    and _NUMBER.sub("#", text) == _NUMBER.sub("#", previous)
                )
            ):
                self._activity_lines.pop()
        if self._started_at is not None:
            self._update_elapsed()
        self._activity_lines.append((_format_elapsed(self._elapsed), event.name, text))
        self._render_activity()

    def _render_activity(self) -> None:
        """Write the feed oldest first, like the Verbose terminal, and keep the reader's place.

        A reader at the newest line is carried along with it; one who scrolled
        up to read stays where they are. Lines that come in columns, such as a
        package table, get a monospace font so the columns line up.
        """
        view = self._activity
        bar = view.verticalScrollBar()
        where, follow = bar.value(), bar.value() >= bar.maximum()
        cursor = QTextCursor(view.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.removeSelectedText()
        for index, (timestamp, _step, line) in enumerate(self._activity_lines):
            if index:
                cursor.insertText("\n\n")
            cursor.insertText(f"{timestamp}   ")
            cursor.insertText(line, self._mono_format if _is_columnar(line) else QTextCharFormat())
        cursor.endEditBlock()
        bar.setValue(bar.maximum() if follow else min(where, bar.maximum()))

    def _update_step_item(self, name: str) -> None:
        step = self._steps.get(name)
        if step is None:
            return
        icon_kind, word = _STEP_STATUS.get(step.status, ("pending", "…"))
        decision = self._decision
        if self._returncode is not None and step.status in ("pending", "running", "ended"):
            icon_kind, word = "unconfirmed", "Unconfirmed"
        elif (
            isinstance(decision, RetryPrompt)
            and decision.step_name == name
            or isinstance(decision, PromptRequest)
            and self._current_step == name
        ):
            icon_kind, word = "warning", "Needs your answer"
        elif isinstance(decision, AskpassRequest) and self._current_step == name:
            icon_kind, word = "warning", "Needs a password"
        elif self._pager is not None and decision is None and self._current_step == name:
            icon_kind, word = "warning", "Waiting for you"
        item = self._step_items.get(name)
        if item is None:
            item = QListWidgetItem()
            self._step_items[name] = item
            self._step_list.addItem(item)
            self._step_list.scrollToBottom()
        # How long a step took is worth a word once it ended; a skipped one ran for nothing.
        if step.duration_s is not None and step.status in ("ended", "succeeded", "failed"):
            word += f" · {_duration_label(step.duration_s)}"
        item.setText(f"{name}\n{word}")
        item.setIcon(status_pixmap(icon_kind, ICON_SM))
        detail = step.reason or step.latest_line
        if icon_kind == "completed":
            detail = "Waiting for Topgrade to report the result."
        elif icon_kind == "unconfirmed":
            detail = "The run ended without a result for this step."
        item.setToolTip(f"{name} · {word}\n{detail}".strip())

    def _handle_pty_prompt(self, event: PromptRequest | RetryPrompt) -> None:
        if isinstance(event, RetryPrompt) and event.step_name is None:
            event = RetryPrompt(self._failed_step or self._current_step)
        if not self.is_active or self._cancelling or self._pty_prompt == event:
            return
        self._pty_prompt = event
        self._announced_pty_prompt = False
        self._prompt_in_terminal = False
        if self._askpass_requests:
            return
        self._show_new_decision()

    def _handle_askpass(self, event: AskpassRequest) -> None:
        if not self.is_active or self._cancelling:
            return
        if event not in self._askpass_requests:
            self._askpass_requests.append(event)
            if len(self._askpass_requests) == 1:
                self._show_new_decision()

    def _expire_askpass(self, request_id: int) -> None:
        request = next(
            (request for request in self._askpass_requests if request.request_id == request_id),
            None,
        )
        if request is None:
            return
        visible = request is self._askpass_requests[0]
        self._askpass_requests.remove(request)
        if visible:
            self._show_next_decision()

    def _show_new_decision(self) -> None:
        self._render_decision()
        if isinstance(self._decision, AskpassRequest):
            self._notify_if_unseen("Topgrade needs a password", self._prompt_label.text())
        elif self._decision is not None:
            if not self._announced_pty_prompt:
                self._announced_pty_prompt = True
                self._notify_if_unseen("Topgrade needs your answer", self._prompt_label.text())
        elif not self._pager_announced:
            self._pager_announced = True
            # A notice stands alone: it says what is open, not only how the bar continues.
            self._notify_if_unseen(
                "Topgrade is waiting for you",
                f"{self._prompt_label.text()}. The update continues once it is closed.",
            )
        self._request_attention()
        self.focus_pending_input()

    def _request_attention(self) -> None:
        # No focus grab. The notification and the taskbar's attention mark say
        # that the window is waiting; the user comes to it when they are ready.
        if self.isHidden() or self.isMinimized():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            try:
                self.showNormal()
            finally:
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        if not self.isActiveWindow():
            QApplication.alert(self)  # until the window is activated

    def _render_decision(self) -> None:
        self._record_output()
        decision = self._decision
        if decision is not None:
            self._render_prompt_controls(decision)
        elif self._pager is not None:
            self._render_pager_controls()
        else:
            self._prompt_bar.hide()
            self._prompt_input.clear()
            self._render_key_buttons("", [])
            self._prompt_hint.hide()
            self._refresh_subtitle()
        self._refresh_progress()
        for name in self._step_order:
            self._update_step_item(name)

    def _render_prompt_controls(
        self, decision: AskpassRequest | PromptRequest | RetryPrompt
    ) -> None:
        prompt_detail = ""
        step = self._current_step
        status = "Waiting for your answer"
        retry = isinstance(decision, RetryPrompt)
        yesno = isinstance(decision, PromptRequest) and not decision.free_text
        password = isinstance(decision, AskpassRequest)
        typed = isinstance(decision, PromptRequest) and decision.free_text

        if isinstance(decision, RetryPrompt):
            step = decision.step_name or self._failed_step or step
            question = f"Retry the {step} step?" if step else "Retry the failed step?"
            failed = self._steps.get(step or "")
            if failed is not None:
                # A reason explains the retry; a progress line such as "61%" does not.
                prompt_detail = failed.reason or _informative(failed.latest_line)
        elif isinstance(decision, AskpassRequest):
            status = "Waiting for a password"
            question = f"Password required for {step}" if step else "Password required"
            prompt_detail = decision.prompt
        else:
            question = decision.question
        detail = "Answer in the terminal" if self._prompt_in_terminal and not password else ""
        if isinstance(decision, PromptRequest) and step and not detail:
            detail = f"Step · {_bounded(step, 100)}"
        tray_status = f"{status} · {step}" if step else status
        self._set_state("warning", status, detail, status=tray_status)

        self._prompt_label.setText(_bounded(question, 350))
        self._prompt_label.setToolTip(question)
        self._prompt_detail.setText(_bounded(prompt_detail, 350))
        self._prompt_detail.setToolTip(prompt_detail)
        self._prompt_detail.setVisible(bool(prompt_detail))
        self._btn_prompt_yes.setVisible(yesno)
        self._btn_prompt_no.setVisible(yesno)
        if yesno:
            # The answer Enter gives is marked as the one to take, not only focused.
            default_yes = _default_yes(question)
            set_primary(self._btn_prompt_yes if default_yes else self._btn_prompt_no)
            set_plain(self._btn_prompt_no if default_yes else self._btn_prompt_yes)
        keys = _menu_keys(question) if typed else []
        if keys or self._prompt_key_buttons:
            self._render_key_buttons(question, keys)
        default = _advertised_default(question) if typed and not keys else None
        self._prompt_hint.setText(f"Enter alone sends {default}, the default." if default else "")
        self._prompt_hint.setVisible(default is not None and not self._prompt_in_terminal)
        self._btn_prompt_term.setVisible(yesno or typed)
        self._btn_retry.setVisible(retry)
        self._btn_skip.setVisible(retry)
        self._btn_retry_more.setVisible(retry)
        self._btn_pager_read.hide()
        self._btn_pager_close.hide()
        # A key menu takes its keys and nothing else, so there is nothing to type.
        typing = password or (typed and not keys)
        self._prompt_input.clear()
        self._prompt_input.setVisible(typing)
        self._prompt_input.setEchoMode(
            QLineEdit.EchoMode.Password if password else QLineEdit.EchoMode.Normal
        )
        placeholder = "Password" if password else "Answer"
        self._prompt_input.setPlaceholderText(placeholder)
        self._prompt_input.setAccessibleName(placeholder)
        self._btn_prompt_send.setText("Authenticate" if password else "Send")
        self._btn_prompt_send.setVisible(typing)
        self._btn_prompt_cancel.setVisible(password)
        self._prompt_bar.setVisible(password or not self._prompt_in_terminal)

    def _render_pager_controls(self) -> None:
        """Say what is open, how to move in it, and how to get the update going again."""
        program = self._pager
        if program is None:
            return
        step = self._current_step
        status = "Waiting for you"
        detail = f"Step · {_bounded(step, 100)}" if step else ""
        tray_status = f"{status} · {step}" if step else status
        self._set_state("warning", status, detail, status=tray_status)

        simple = self._stack.currentIndex() == 0
        reading = "Scroll with Enter or Space; press q to close it."
        if simple:  # the terminal, and with it the document, is not on screen
            reading = "Open the terminal to read it, or close it now."
        question = f"A page viewer ({program}) is open in the terminal"
        self._prompt_label.setText(question)
        self._prompt_label.setToolTip("")
        text = f"The update continues once it is closed. {reading}"
        self._prompt_detail.setText(text)
        self._prompt_detail.setToolTip(text)
        self._prompt_detail.show()
        for button in (
            self._btn_prompt_yes,
            self._btn_prompt_no,
            self._btn_prompt_term,
            self._btn_retry,
            self._btn_skip,
            self._btn_retry_more,
            self._btn_prompt_send,
            self._btn_prompt_cancel,
        ):
            button.hide()
        self._prompt_input.clear()
        self._prompt_input.hide()
        self._render_key_buttons("", [])
        self._prompt_hint.hide()
        self._btn_pager_read.setVisible(simple)
        self._btn_pager_close.setEnabled(True)
        self._btn_pager_close.show()
        self._prompt_bar.show()

    def _handle_pager(self, event: PagerOpened) -> None:
        if not self.is_active or self._cancelling or self._pager == event.program:
            return
        self._pager = event.program
        self._pager_close_sent_at = None
        self._pager_close_timer.stop()
        if self._decision is None:
            self._show_new_decision()

    def _close_pager_view(self) -> None:
        self._pager = None
        self._pager_announced = False
        self._pager_close_sent_at = None
        self._pager_close_timer.stop()
        if self._decision is None:
            self._render_decision()

    def _read_pager_in_terminal(self) -> None:
        self._set_mode("verbose")

    def _close_pager(self) -> None:
        """Close the viewer from here, as pressing q in the terminal does."""
        sent = self._pager_close_sent_at
        if sent is not None and time.monotonic() - sent < 2.0:
            return
        self._pager_close_sent_at = time.monotonic()
        # One q only: a second would reach the command behind the viewer. The
        # bar goes away when the session reports the viewer closed; if it did
        # not, the button wakes up by itself.
        self._btn_pager_close.setEnabled(False)
        self._pty_write("q")
        self._pager_close_timer.start(2000)

    def _render_key_buttons(self, question: str, keys: list[str]) -> None:
        """Offer a button per key of a menu prompt, such as pacdiff's [v/m/s/r/o/q].

        Each button sends its key, exactly as typing it would.
        """
        row = self._prompt_keys_row
        self._prompt_key_buttons = []
        while row.count():
            item = row.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()  # gone at once; the event loop frees it a moment later
                widget.deleteLater()
        if self._prompt_in_terminal:
            return
        for key in keys:
            button = QPushButton(_bounded(_key_label(question, key), 28))
            button.clicked.connect(partial(self._answer_prompt, key))
            row.addWidget(button)
            self._prompt_key_buttons.append(button)

    def focus_pending_input(self) -> None:
        """Restore keyboard focus to the latest answer or its terminal."""
        decision = self._decision
        if isinstance(decision, AskpassRequest):
            self._prompt_input.setFocus()
        elif self._prompt_in_terminal:
            self._term.focus_terminal()
        elif isinstance(decision, RetryPrompt):
            self._btn_retry.setFocus()
        elif isinstance(decision, PromptRequest):
            if decision.free_text:
                self._prompt_input.setFocus()
            elif _default_yes(decision.question):
                # Enter answers with the capitalised default, as it does in a terminal.
                self._btn_prompt_yes.setFocus()
            else:
                self._btn_prompt_no.setFocus()
        elif self._pager is not None and self._stack.currentIndex() == 1:
            self._term.focus_terminal()  # the viewer takes Enter, Space and q from there

    def _notify_if_unseen(self, summary: str, body: str) -> None:
        if not self._cfg.notifications.enabled:
            return
        if self.isVisible() and self.isActiveWindow() and not self.isMinimized():
            return
        send_message(summary, body)

    def _send_prompt_text(self) -> None:
        text = self._prompt_input.text()
        if isinstance(self._decision, AskpassRequest):
            self._answer_password(text)
        else:
            # An empty answer is meaningful: Enter accepts the command's default.
            self._answer_prompt(text)

    def _answer_password(self, password: str | None) -> None:
        if not self._askpass_requests:
            return
        request = self._askpass_requests.popleft()
        if self._session is not None:
            self._session.reply_askpass(request.request_id, password)
        self._show_next_decision()

    def _show_next_decision(self) -> None:
        if self._blocked:
            self._show_new_decision()
        else:
            self._render_decision()

    def _answer_retry(self, key: str) -> None:
        if not isinstance(self._decision, RetryPrompt):
            return
        self._clear_pty_prompt()
        if key == "s":
            self._set_mode("verbose")
        self._pty_write(key)

    def _answer_prompt(self, answer: str) -> None:
        if isinstance(self._decision, PromptRequest):
            self._clear_pty_prompt()
            self._pty_write(f"{answer}\n")

    def _prompt_to_terminal(self) -> None:
        self._prompt_in_terminal = True
        self._set_mode("verbose")
        self._render_decision()

    def _clear_pty_prompt(self) -> None:
        self._pty_prompt = None
        self._prompt_in_terminal = False
        if self._askpass_requests:
            return
        if self._pager is not None:
            self._show_new_decision()  # the viewer was waiting behind the question
        else:
            self._render_decision()

    def _terminal_input(self, data: str) -> None:
        self._pty_write(data)
        submitted = "\r" in data or "\n" in data or data == "\x04"
        retry_choice = isinstance(self._pty_prompt, RetryPrompt) and data.lower() in {
            "y",
            "n",
            "s",
            "q",
        }
        if self._pty_prompt is not None and (submitted or retry_choice):
            self._clear_pty_prompt()

    def _pty_write(self, data: str) -> None:
        if self._session is not None:
            self._session.write(data)

    def _on_term_resize(self, rows: int, cols: int) -> None:
        self._terminal_size = (rows, cols)
        if self._session is not None:
            self._session.resize(rows, cols)

    def confirm_stop(self) -> bool:
        """Ask before interrupting an active update. A preview changes nothing, so it just stops."""
        if self._session is None or not self._session.running:
            return True
        if self._is_dry_run:
            return True
        prompt = "Stopping Topgrade partway can leave packages half-installed. Stop anyway?"
        answer = QMessageBox.question(
            self,
            self._stop_text + "?",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _cancel(self) -> None:
        """Stop the run. The button exists only while one is active."""
        if self._session is None or not self.is_active:
            return
        if self._session.running and self.confirm_stop() and self.is_active:
            self._cancelling = True
            self._pty_prompt = None
            self._pager = None
            self._askpass_requests.clear()
            self._prompt_in_terminal = False
            self._render_decision()
            self._set_state("warning", "Stopping Topgrade…", "", window="Stopping the update")
            self._btn_cancel.setEnabled(False)
            self._session.cancel()

    def _set_stopped_controls(self) -> None:
        self._btn_hide.hide()
        self._btn_cancel.hide()
        self._btn_close.setEnabled(True)
        self._btn_close.setDefault(False)
        set_plain(self._btn_close)

    def _show_run_warning(self, message: str) -> None:
        if message not in self._run_warnings:
            self._run_warnings.append(message)
        warnings = "\n".join(self._run_warnings)
        self._warning_label.setText(_bounded(warnings, 260))
        self._warning_label.setToolTip(warnings)
        self._warning_label.show()

    def _finish(self, event: SessionFinished) -> None:
        if self._returncode is not None:
            return
        self._timer.stop()
        self._spin_timer.stop()
        self._flush_output()
        self._quiet.hide()
        self._update_elapsed()
        self._returncode = event.returncode
        self._task_progress.update(None)
        self._log_path = event.log_path
        self._failed_step = event.failed_step
        self._pty_prompt = None
        self._pager = None
        self._askpass_requests.clear()
        self._prompt_in_terminal = False
        self._prompt_bar.hide()
        self._prompt_input.clear()
        for name in self._step_order:
            self._update_step_item(name)
        self._set_stopped_controls()
        prune_runs(self._runs_dir)
        if event.transcript_incomplete and not self._transcript_incomplete:
            self._show_run_warning("Transcript is incomplete. Verbose still has the live output.")

        run_name = "Preview" if self._is_dry_run else "Update"
        if event.cancelled:
            self._progress.hide()
            self._failure_card.hide()
            self._btn_try_again.show()
            summary = f"{run_name} stopped after {_format_elapsed(self._elapsed)}."
            self._set_state("skipped", f"{run_name} cancelled", summary)
            notice = f"{run_name} cancelled"
        elif event.returncode == 0:
            self._progress.show()
            self._failure_card.hide()
            self._progress.setRange(0, 1)
            self._progress.setValue(1)
            notice = f"{run_name} finished"
            summary = (
                "No changes were made." if self._is_dry_run else "Topgrade finished successfully."
            )
            self._set_state("done", f"{run_name} complete", summary)
            if self._is_dry_run and self._on_run_for_real is not None:
                self._btn_run_real.show()
                self._btn_run_real.setDefault(True)
            else:
                self._btn_close.setDefault(True)
                set_primary(self._btn_close)
        else:
            self._progress.hide()
            failed = self._failed_step or self._current_step
            detail = f"Exit code {event.returncode}"
            if failed:
                detail = f"{_bounded(failed, 100)} failed · {detail}"
            reason = self._failure_reason()
            summary = f"{detail}\n{reason}" if reason else detail
            self._set_state("failed", f"{run_name} failed", summary)
            self._subtitle_label.setToolTip(self._failure_reason(full=True) or "")
            self._failed_steps = self._collect_failed_steps(failed)
            self._show_failure_card(event.returncode)
            self._btn_try_again.show()
            # One default for keyboard and mouse alike; Diagnose stays secondary.
            self._btn_try_again.setDefault(True)
            self._diagnosable = True
            self._refresh_diagnose_visibility()
            notice = f"{run_name} failed"
        self._notify_if_unseen(notice, f"{summary}\n{self._scope}")
        self._emit_finished(event.returncode)

    def _emit_finished(self, returncode: int) -> None:
        self.finished.emit(returncode)
        if self._on_finished is not None:
            self._on_finished(returncode)

    def _failure_reason(self, *, full: bool = False) -> str | None:
        step = self._steps.get(self._failed_step or "")
        reason = step.reason if step is not None else None
        if not reason or full:
            return reason
        return _bounded(" ".join(reason.split()), 240)

    def _collect_failed_steps(self, fallback: str | None) -> list[str]:
        steps = [
            name for name in self._step_order
            if self._steps.get(name) is not None and self._steps[name].status == "failed"
        ]
        if not steps and fallback:
            steps = [fallback]
        return steps

    def _collect_failure_excerpt(self, failed_steps: list[str]) -> str:
        parts: list[str] = []
        for name in failed_steps:
            step = self._steps.get(name)
            if step is None or not step.reason:
                continue
            parts.append(f"{name}: {step.reason.strip()}")
        if parts:
            return "\n".join(parts)
        return self._log_tail()

    def _log_tail(self) -> str:
        if self._log_path is None or not self._log_path.is_file():
            return ""
        try:
            text = self._log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        lines = [line for line in strip_ansi(text).splitlines() if line.strip()]
        return "\n".join(lines[-8:])[-800:]

    def _show_failure_card(self, returncode: int) -> None:
        excerpt = self._collect_failure_excerpt(self._failed_steps)
        self._failure_excerpt = excerpt
        failed = ", ".join(self._failed_steps) or "unknown"
        lines = [
            f"Exit code {returncode} · {self._scope} · {_format_elapsed(self._elapsed)}",
            f"Failed step(s): {failed}",
        ]
        if excerpt:
            lines.extend(["", excerpt])
        summary = "\n".join(lines)
        self._failure_summary.setText(_bounded(summary, 1600))
        self._failure_summary.setToolTip(summary)
        self._retry_step = next(
            (
                only for name in self._failed_steps
                if (only := only_step_for_step(name)) is not None
            ),
            None,
        )
        self._btn_retry_failed.setVisible(self._retry_step is not None)
        if self._retry_step is not None:
            self._btn_retry_failed.setToolTip(
                f"Run topgrade --only {self._retry_step} instead of the whole update"
            )
        self._failure_card.show()

    def _diagnostics_text(self) -> str:
        failed = ", ".join(self._failed_steps) or "unknown"
        code = "unknown" if self._returncode is None else str(self._returncode)
        return "\n".join([
            "Uptray update failure",
            f"Scope: {self._scope}",
            f"Failed step(s): {failed}",
            f"Exit code: {code}",
            f"Duration: {_format_elapsed(self._elapsed)}",
            "Error excerpt:",
            self._failure_excerpt or "(no error lines captured)",
            f"Log: {self._log_path or 'unavailable'}",
        ])

    def _copy_diagnostics(self) -> None:
        QApplication.clipboard().setText(self._diagnostics_text())

    def _diagnose_prompt(self) -> str:
        return build_diagnose_prompt(
            returncode=self._returncode,
            failed_step=self._failed_step or self._current_step,
            log_path=self._log_path or Path("."),
            reason=self._failure_reason(full=True),
        )

    def _run_for_real(self) -> None:
        if self._on_run_for_real is not None:
            self._on_run_for_real()

    def _review_log(self) -> None:
        ReviewLogDialog(current=self._log_path, runs_dir=self._runs_dir, parent=self).exec()

    def _toggle_diagnose(self) -> None:
        if self._diagnose.isVisible():
            save_window_state(None, "run_window/diagnose", self._splitter)
            self._diagnose.hide()
            self._splitter.setSizes([1000, 0])
            self._refresh_diagnose_visibility()
            return
        self._diagnose.show()
        if restore_window_state(None, "run_window/diagnose", self._splitter):
            return
        total = max(1, sum(self._splitter.sizes()) or self._splitter.height())
        self._splitter.setSizes([int(total * 0.62), int(total * 0.38)])

    def _refresh_diagnose_visibility(self) -> None:
        """Offer Diagnose after a failed run, or while its drawer is open to close it."""
        self._btn_diagnose.setVisible(self._diagnosable or not self._diagnose.isHidden())

    def shutdown(self) -> None:
        """Stop any running session and close for real (used on app quit)."""
        self._quitting = True
        self._task_progress.update(None)
        self.close()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        # Terminal keys must still reach the PTY when Verbose has focus.
        if event.key() == Qt.Key.Key_Escape and not self._escape_is_taken():
            # After the run this closes the window. While it runs the same
            # request only hides it (see closeEvent), exactly as the ✕ does.
            self.close()
            return
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self._decision is not None:
            focus = self.focusWidget()
            if isinstance(focus, QPushButton) and self._prompt_bar.isAncestorOf(focus):
                focus.click()
                return
        super().keyPressEvent(event)

    def _escape_is_taken(self) -> bool:
        """During a run, Esc belongs to the terminal or to a question waiting for an answer."""
        if not self.is_active:
            return False
        focus = self.focusWidget()
        if focus is not None and self._term.isAncestorOf(focus):
            return True
        return self._pty_prompt is not None or bool(self._askpass_requests)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        save_window_state(self, "run_window", self._body)
        if self.is_active and self._session is not None:
            event.ignore()
            self.hide()
            if not self._background_notice_sent:
                # This confirms the user's action, even with notifications disabled.
                self._background_notice_sent = True
                send_message(
                    "Still running in the background",
                    "Choose Open current run in the tray to bring the window back.",
                )
            return
        self._quitting = True  # A queued _start must not run after closing.
        self._timer.stop()
        self._spin_timer.stop()
        self._prompt_input.clear()
        if self._session is not None and self._session.running:
            self._session.cancel()
            self._session.wait(timeout=2)
            self._session.close()
        self._diagnose.close_session()
        super().closeEvent(event)
        self.closed.emit()
