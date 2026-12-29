"""Dialogs for the system tray applet."""

from __future__ import annotations

import html
from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFontDatabase,
    QKeyEvent,
    QKeySequence,
    QShortcut,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from uptray.core.checkers import has_package_sources
from uptray.core.links import upstream_url
from uptray.core.maintenance import CACHE_WARN_BYTES
from uptray.core.run_history import RunSummary, list_runs
from uptray.core.run_metadata import describe_run_scope
from uptray.core.text import count, listing, time_ago
from uptray.core.topgrade_config import ONLY_STEP_FOR_SOURCE
from uptray.core.topgrade_session import default_runs_dir, strip_ansi
from uptray.gui.find_bar import FindBar, apply_text_matches, find_text_matches
from uptray.gui.icons import ICON_MD, ICON_SM, ICON_XL, status_pixmap
from uptray.gui.style import (
    apply_theme,
    colors,
    restore_window_state,
    role_font,
    save_window_state,
    set_primary,
    tag_card,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from datetime import datetime
    from pathlib import Path

    from uptray.core.history import UpgradeSession
    from uptray.core.maintenance import MaintenanceFinding
    from uptray.core.models import CheckResult

APP_NAME = "Uptray"


def open_url(url: str) -> None:
    """Open a URL in the user's default browser; empty URLs are ignored."""
    if url:
        QDesktopServices.openUrl(QUrl(url))


def format_updates_text(results: list[CheckResult]) -> str:
    """Render check results as the shared plain-text update listing."""
    lines: list[str] = []
    for result in results:
        if result.updates:
            lines.append(f"{result.source} ({len(result.updates)})")
            for update in result.updates:
                branch = f" ({update.branch})" if update.branch else ""
                lines.append(f"  {update.name}{branch} {update.old_version} → {update.new_version}")
            lines.append("")
        if result.error is not None:
            lines.append(f"{result.source}: check failed — {result.error}")
            lines.append("")
    return "\n".join(lines).rstrip()


def _make_header(title: str, subtitle: str | None = None) -> QWidget:
    """Build a title/subtitle header block with typographic hierarchy."""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    label = QLabel(title)
    label.setFont(role_font(label.font(), "title", bold=True))
    layout.addWidget(label)
    if subtitle:
        tokens = colors()
        sub = QLabel(f'<span style="color:{tokens["muted"]}">{subtitle}</span>')
        layout.addWidget(sub)
    return box


def _banner(text: str, detail: str, kind: str = "warning") -> QFrame:
    """Build a tinted banner strip with a status icon and two-line message."""
    tokens = colors()
    fg_key, bg_key = (
        ("warning", "warning_bg") if kind == "warning" else ("danger", "danger_bg")
    )
    frame = QFrame()
    frame.setStyleSheet(
        f"QFrame {{ background: {tokens[bg_key]};"
        f" border: 1px solid {tokens[fg_key]}; border-radius: 10px; }}"
        "QLabel { background: transparent; border: none; }"
    )
    row = QHBoxLayout(frame)
    row.setContentsMargins(12, 8, 12, 8)
    row.setSpacing(10)
    icon = QLabel()
    icon.setPixmap(status_pixmap(kind, ICON_MD))
    row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
    text_box = QVBoxLayout()
    text_box.setSpacing(0)
    title = QLabel(f"<b>{text}</b>")
    sub = QLabel(f'<span style="color:{tokens[fg_key]}">{detail}</span>')
    text_box.addWidget(title)
    text_box.addWidget(sub)
    row.addLayout(text_box, 1)
    return frame


def _monospace() -> str:
    """Return the platform fixed-pitch font family for log panes."""
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()


def _updates_title(total: int, results: list[CheckResult]) -> str:
    """Headline for the updates dialog, which also opens with nothing to list."""
    if total:
        return f"{count(total, 'update')} available"
    if any(r.error is not None for r in results):
        return "Some sources couldn't be checked"
    if not has_package_sources(results):
        return "No package sources checked"
    return "You're up to date"


def _failed_checks(failed: list[CheckResult]) -> tuple[str, str]:
    """Title and detail for the banner about sources that could not be checked."""
    title = f"{count(len(failed), 'source')} couldn't be checked"
    names = listing(result.source for result in failed)
    return title, f"Updates from {names} may be missing."


def _button(
    row: QBoxLayout,
    text: str,
    slot: Callable[[], object],
    *,
    tooltip: str | None = None,
    primary: bool = False,
) -> QPushButton:
    """Add a button to a row; a primary one carries the accent fill."""
    button = QPushButton(text)
    if tooltip:
        button.setToolTip(tooltip)
    button.clicked.connect(slot)
    if primary:
        set_primary(button)
    row.addWidget(button)
    return button


def _status_panel(kind: str | None, title: str, detail: str) -> QWidget:
    """Build a centred status block: icon, headline and one muted line.

    It is what a dialog shows when there is nothing to list ("Nothing to
    update"), or with ``kind`` None a busy indicator while a check runs.
    """
    layout = QVBoxLayout()
    layout.setContentsMargins(24, 16, 24, 16)
    layout.setSpacing(2)
    layout.addStretch()
    if kind is None:
        busy = QProgressBar()
        busy.setRange(0, 0)
        busy.setTextVisible(False)
        busy.setFixedWidth(220)
        busy.setAccessibleName("Checking for updates")
        busy_row = QHBoxLayout()
        busy_row.addStretch()
        busy_row.addWidget(busy)
        busy_row.addStretch()
        layout.addLayout(busy_row)
        layout.addSpacing(14)
    else:
        icon = QLabel()
        icon.setPixmap(status_pixmap(kind, ICON_XL))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(icon)
        layout.addSpacing(10)
    heading = QLabel(f"<b>{title}</b>")
    heading.setFont(role_font(heading.font(), "title"))
    heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(heading)
    tokens = colors()
    line = QLabel(f'<span style="color:{tokens["muted"]}">{detail}</span>')
    line.setWordWrap(True)
    line.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(line)
    layout.addStretch()
    panel = QWidget()
    panel.setLayout(layout)
    return panel


# How sources are spelled in a sentence; a custom command keeps its own name.
_SOURCE_NAMES = {"aur": "AUR", "firmware": "Firmware", "flatpak": "Flatpak"}


def _empty_state(results: list[CheckResult], checked_at: datetime | None) -> tuple[str, str, str]:
    """Icon, headline and line for a check that left nothing to list."""
    if not results and checked_at is None:
        return (
            "skipped",
            "No check has run yet",
            "Uptray looks for updates when it starts and then on its schedule.",
        )
    if not has_package_sources(results):
        # The reboot indicator may be on, so do not claim that nothing is.
        return (
            "skipped",
            "Nothing to check",
            "Pick at least one source, such as pacman or Flatpak, in Settings.",
        )
    names = [_SOURCE_NAMES.get(r.source, r.source) for r in results if r.source != "reboot"]
    when = f" {time_ago(checked_at)}" if checked_at is not None else ""
    return "done", "Nothing to update", f"Uptray checked {listing(names)}{when}."


class UpdatesDialog(QDialog):
    """Dialog showing available updates grouped by source in a tree.

    The content follows the tray's checks: `show_results` after one completes
    and `show_checking` while one runs. Only a button that hands over to
    another window closes the dialog; a check it asked for does not.
    """

    def __init__(
        self,
        results: list[CheckResult],
        parent: QDialog | None = None,
        *,
        checked_at: datetime | None = None,
    ) -> None:
        super().__init__(parent)
        apply_theme(self)
        self.setWindowTitle(f"{APP_NAME} — Updates")
        self.setMinimumSize(640, 480)
        self._on_run: Callable[[], None] | None = None
        self._on_preview: Callable[[], None] | None = None
        self._on_run_only: Callable[[list[str]], None] | None = None
        self._on_check: Callable[[], None] | None = None
        self._on_settings: Callable[[], None] | None = None
        self._results: list[CheckResult] = []
        self._reboot_pending = False
        self._typed = ""  # the filter text, kept across checks
        self._source_of_header: dict[QTreeWidgetItem, str] = {}
        # These belong to the content on screen: None while a check is shown running.
        self._filter: QLineEdit | None = None
        self._tree: QTreeWidget | None = None
        self._btn_source: QPushButton | None = None
        self._btn_check: QPushButton | None = None
        self._btn_settings: QPushButton | None = None
        self._btn_close: QPushButton | None = None
        self._shell = QVBoxLayout(self)
        self._shell.setContentsMargins(16, 16, 16, 12)
        self._shell.setSpacing(12)
        self._content: QWidget | None = None
        self._retired: list[QWidget] = []
        restore_window_state(self, "updates_dialog")
        self.show_results(results, checked_at)

    def show_results(self, results: list[CheckResult], checked_at: datetime | None = None) -> None:
        """Show a completed check: the updates, the failed sources, or an empty state."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self._results = [r for r in results if r.source != "reboot"]
        self._reboot_pending = any(r.source == "reboot" and r.updates for r in results)
        self._source_of_header = {}
        total = sum(len(r.updates) for r in self._results)
        failed = [r for r in results if r.error is not None]
        never_checked = not results and checked_at is None
        ago = time_ago(checked_at) if checked_at is not None else None

        subtitle = [f"{r.source} {len(r.updates)}" for r in self._results if r.updates]
        if ago is not None and not never_checked:
            subtitle.append(f"checked {ago}")
        title = "Not checked yet" if never_checked else _updates_title(total, results)
        layout.addWidget(_make_header(title, " · ".join(subtitle)))

        if failed and total:
            # With no updates the title already says it; the rows below explain.
            layout.addWidget(_banner(*_failed_checks(failed), kind="warning"))
        if self._reboot_pending:
            layout.addWidget(
                _banner(
                    "Reboot required",
                    "Restart to finish applying system updates.",
                    kind="warning",
                )
            )

        if total or failed:
            layout.addWidget(self._build_filter())
            tree = self._build_tree(results)
            layout.addWidget(tree, 1)
            layout.addLayout(self._build_source_row(tree))
        else:
            self._filter = self._tree = self._btn_source = None
            layout.addWidget(_status_panel(*_empty_state(results, checked_at)), 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._btn_check = self._btn_settings = None
        if total == 0 and failed:
            # Nothing to update: offer the ways forward instead of Update now.
            self._btn_settings = _button(btn_row, "Settings…", self._open_settings)
            self._btn_check = _button(
                btn_row,
                "Check again",
                self._check_again,
                tooltip="Look for updates again now",
                primary=True,
            )
        elif not (total or failed):
            if never_checked:
                self._btn_check = _button(
                    btn_row,
                    "Check now",
                    self._check_again,
                    tooltip="Look for updates now",
                    primary=True,
                )
            elif not has_package_sources(results):
                self._btn_settings = _button(
                    btn_row, "Settings…", self._open_settings, primary=True
                )
            else:
                self._btn_check = _button(
                    btn_row,
                    "Check again",
                    self._check_again,
                    tooltip="Look for updates again now",
                    primary=True,
                )
        else:
            _button(btn_row, "Preview updates", self._preview)
            _button(
                btn_row,
                "Update now",
                self._run_topgrade,
                tooltip="Run topgrade to bring everything up to date",
                primary=True,
            )
        self._btn_close = _button(btn_row, "Close", self.close)
        layout.addLayout(btn_row)

        self._set_content(content)
        if self._typed and self._filter is not None:
            self._filter.setText(self._typed)  # what the user was filtering for survives a check
        self._focus_default()

    def show_checking(self, waiting: str | None = None) -> None:
        """Show a check under way, or why none is running: "offline" or "update"."""
        title, kind, heading, detail = {
            None: (
                "Checking for updates…",
                None,
                "Looking for updates",
                "Results appear here as soon as the check finishes.",
            ),
            "offline": (
                "Waiting for network",
                "skipped",
                "Uptray is offline",
                "It looks for updates again by itself once a connection is back.",
            ),
            "update": (
                "Update in progress",
                "running",
                "An update is running",
                "Uptray looks for updates again when it finishes.",
            ),
        }[waiting]
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(_make_header(title))
        layout.addWidget(_status_panel(kind, heading, detail), 1)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self._filter = self._tree = self._btn_source = None
        self._btn_check = self._btn_settings = None
        self._btn_close = _button(btn_row, "Close", self.close)
        layout.addLayout(btn_row)
        self._set_content(content)
        self._focus_default()

    def _set_content(self, content: QWidget) -> None:
        old, self._content = self._content, content
        if old is not None:
            # Out of the window at once, but deleted only when control returns to
            # the event loop: this can run inside a click from one of its buttons.
            self._shell.removeWidget(old)
            old.hide()
            old.setParent(None)
            retired = self._retired
            retired.append(old)  # keeps it alive until then
            # Captures the list rather than the dialog, which may be gone by then.
            old.destroyed.connect(lambda _object: retired.remove(old))
            old.deleteLater()
        self._shell.addWidget(content, 1)
        content.show()  # now, not on the next pass of the event loop

    def _focus_default(self) -> None:
        """After the content changes under the user, focus where they continue."""
        if not self.isVisible():
            return  # Qt picks the first control when the dialog first opens
        for widget in (self._filter, self._btn_check, self._btn_settings, self._btn_close):
            if widget is not None:
                widget.setFocus()
                return

    def _build_filter(self) -> QLineEdit:
        self._filter = QLineEdit()
        self._filter.setAccessibleName("Filter packages")
        self._filter.setPlaceholderText("Filter packages… (Ctrl+F)")
        self._filter.setClearButtonEnabled(True)
        self._filter.textChanged.connect(self._apply_filter)
        # Parented to the filter so it leaves with the list it belongs to.
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self._filter).activated.connect(
            self._focus_filter
        )
        return self._filter

    def _build_tree(self, results: list[CheckResult]) -> QTreeWidget:
        self._tree = tree = QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderLabels(["Package", "Current", "New"])
        tree.setRootIsDecorated(True)
        tree.setIconSize(QSize(ICON_SM, ICON_SM))
        tree.setUniformRowHeights(True)
        tree.itemActivated.connect(self._on_package_activated)
        tree.setToolTip("Double-click a package or press Enter to open its project page.")
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(self._source_menu)

        for result in results:
            if result.updates and result.source != "reboot":
                source_item = QTreeWidgetItem(
                    tree, [f"{result.source} ({len(result.updates)})"]
                )
                source_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self._source_of_header[source_item] = result.source
                font = source_item.font(0)
                font.setBold(True)
                source_item.setFont(0, font)
                for update in result.updates:
                    branch = f" ({update.branch})" if update.branch else ""
                    QTreeWidgetItem(
                        source_item,
                        [f"{update.name}{branch}", update.old_version, update.new_version],
                    )
            if result.error is not None:
                tokens = colors()
                error_item = QTreeWidgetItem(
                    tree,
                    [f"{result.source}: check failed — {result.error}"],
                )
                error_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                error_item.setIcon(0, status_pixmap("warning", ICON_SM))
                error_item.setForeground(0, QColor(tokens["warning"]))
                error_item.setToolTip(0, result.error)

        tree.expandAll()
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        return tree

    def _build_source_row(self, tree: QTreeWidget) -> QHBoxLayout:
        source_row = QHBoxLayout()
        self._btn_source = QPushButton("Update selected source")
        self._btn_source.clicked.connect(self._run_selected_source)
        tree.currentItemChanged.connect(self._sync_source_action)
        self._sync_source_action()
        source_row.addWidget(self._btn_source)
        source_row.addStretch()
        btn_copy = QPushButton("Copy list")
        btn_copy.setToolTip("Copy the full update list as plain text")
        btn_copy.clicked.connect(self._copy_list)
        source_row.addWidget(btn_copy)
        return source_row

    def done(self, result: int) -> None:
        save_window_state(self, "updates_dialog")
        super().done(result)

    def set_on_run(self, callback: Callable[[], None]) -> None:
        """Set the callback for the Update now button."""
        self._on_run = callback

    def set_on_preview(self, callback: Callable[[], None]) -> None:
        """Set the callback for the Preview updates button."""
        self._on_preview = callback

    def set_on_run_only(self, callback: Callable[[list[str]], None]) -> None:
        """Set the callback for "Update only this source" (receives topgrade args)."""
        self._on_run_only = callback
        self._sync_source_action()

    def set_on_check(self, callback: Callable[[], None]) -> None:
        """Set the callback for Check again and Check now.

        The dialog stays open; the owner answers with `show_checking`, then
        `show_results` when the check has run.
        """
        self._on_check = callback

    def set_on_settings(self, callback: Callable[[], None]) -> None:
        """Set the callback for the Settings button."""
        self._on_settings = callback

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        # QDialog otherwise forwards Return from a line edit to its default button.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not isinstance(
            self.focusWidget(), QPushButton
        ):
            event.accept()
            return
        super().keyPressEvent(event)

    def _focus_filter(self) -> None:
        if self._filter is not None:
            self._filter.setFocus()
            self._filter.selectAll()

    def _source_menu(self, pos: QPoint) -> None:
        tree = self._tree
        if tree is None:
            return
        item = tree.itemAt(pos)
        step = self._step_for_item(item)
        if step is None or self._on_run_only is None:
            return
        menu = QMenu(self)
        action = menu.addAction(describe_run_scope(["--only", step]))
        action.triggered.connect(lambda: self._run_only(step))
        menu.exec(tree.viewport().mapToGlobal(pos))

    def _step_for_item(self, item: QTreeWidgetItem | None) -> str | None:
        if item is None or item.isHidden():
            return None
        header = item.parent() or item
        if header.isHidden():
            return None
        return ONLY_STEP_FOR_SOURCE.get(self._source_of_header.get(header, ""))

    def _sync_source_action(self) -> None:
        button, tree = self._btn_source, self._tree
        if button is None or tree is None:
            return
        step = self._step_for_item(tree.currentItem())
        button.setText(describe_run_scope(["--only", step]) if step else "Update selected source")
        button.setToolTip(
            f"Run topgrade --only {step}. Steps in your Topgrade misc.only list also run."
            if step else "Select a package or source with a corresponding Topgrade step."
        )
        button.setEnabled(step is not None and self._on_run_only is not None)
        button.setVisible(
            any(source in ONLY_STEP_FOR_SOURCE for source in self._source_of_header.values())
        )

    def _run_selected_source(self) -> None:
        step = self._step_for_item(self._tree.currentItem()) if self._tree is not None else None
        if step:
            self._run_only(step)

    def _run_only(self, step: str) -> None:
        if self._on_run_only:
            self._on_run_only(["--only", step])
        self.close()

    def _apply_filter(self, text: str) -> None:
        """Show only packages whose name matches the filter text."""
        self._typed = text
        tree = self._tree
        if tree is None:
            return
        needle = text.strip().lower()
        for row in range(tree.topLevelItemCount()):
            root = tree.topLevelItem(row)
            if root is None:
                continue
            if root.childCount() == 0:
                # Error rows stay visible unless they clearly don't match.
                root.setHidden(bool(needle) and needle not in root.text(0).lower())
                continue
            visible_children = 0
            for child_row in range(root.childCount()):
                child = root.child(child_row)
                if child is None:
                    continue
                match = needle in child.text(0).lower()
                child.setHidden(bool(needle) and not match)
                if match or not needle:
                    visible_children += 1
            root.setHidden(needle != "" and visible_children == 0)
        self._sync_source_action()

    def _on_package_activated(self, item: QTreeWidgetItem, _column: int) -> None:
        parent = item.parent()
        source = self._source_of_header.get(parent) if parent else None
        if source is None:
            return
        package = item.text(0).split(" (")[0]
        open_url(upstream_url(package, source))

    def _copy_list(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(format_updates_text(self._results))

    def _preview(self) -> None:
        if self._on_preview:
            self._on_preview()
        self.close()

    def _run_topgrade(self) -> None:
        if self._on_run:
            self._on_run()
        self.close()

    def _check_again(self) -> None:
        """Ask for another check. The dialog stays and follows its result."""
        if self._on_check:
            self._on_check()

    def _open_settings(self) -> None:
        if self._on_settings:
            self._on_settings()
        self.close()


def _format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def _run_label(run: RunSummary) -> str:
    stamp = run.started.astimezone().strftime("%Y-%m-%d %H:%M")
    outcome = {
        "ok": "Completed",
        "failed": "Failed",
        "cancelled": "Cancelled",
        "incomplete": "Unconfirmed",
    }[run.outcome]
    if run.outcome == "failed" and run.returncode is not None:
        outcome = f"{outcome} (exit {run.returncode})"
    parts = [stamp, _format_duration(run.duration_s)]
    if run.failed_steps:
        parts.append(run.failed_steps[0])
    if run.transcript_incomplete:
        parts.append("Incomplete log")
    return f"{run.scope} · {outcome}\n" + " · ".join(parts)


class RunLogsPanel(QWidget):
    """Saved topgrade run transcripts: a summary list beside the log text."""

    def __init__(
        self,
        current: Path | None = None,
        *,
        runs_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runs_dir = runs_dir if runs_dir is not None else default_runs_dir()
        runs = list_runs(self._runs_dir)
        self._runs = runs
        self._paths = [run.path for run in runs]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        body = QHBoxLayout()
        body.setSpacing(12)
        self._list = QListWidget()
        self._list.setWordWrap(True)
        for run in runs:
            label = _run_label(run)
            item = QListWidgetItem(f"● {label}" if run.path == current else label, self._list)
            timings = [
                f"{name} · {_format_duration(seconds)}"
                for name, seconds in run.step_durations.items()
            ]
            item.setToolTip("\n".join([label, *timings]))
        self._list.currentRowChanged.connect(self._show_row)
        body.addWidget(self._list, 2)
        self._text = QTextEdit()
        self._text.setReadOnly(True)
        self._text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self._find_bar = FindBar("Find in log…")
        self._find = self._find_bar.edit
        self._find_bar.changed.connect(self._find_from_start)
        self._find_bar.next_requested.connect(self._find_next)
        self._find_bar.prev_requested.connect(self._find_prev)
        self._find_bar.closed.connect(self._close_find)
        self._matches: list[QTextCursor] = []
        self._match_index = -1
        find_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        find_shortcut.activated.connect(self._open_find)
        log_column = QVBoxLayout()
        log_column.addWidget(self._find_bar)
        log_column.addWidget(self._text, 1)
        body.addLayout(log_column, 3)
        layout.addLayout(body, 1)

        btn_folder = QPushButton("Open folder")
        btn_folder.clicked.connect(
            lambda: open_url(QUrl.fromLocalFile(str(self._runs_dir)).toString())
        )
        btn_copy = QPushButton("Copy")
        btn_copy.clicked.connect(
            lambda: QApplication.clipboard().setText(self._text.toPlainText())
        )
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(btn_folder)
        row.addWidget(btn_copy)
        layout.addLayout(row)

        if runs:
            self._list.setCurrentRow(
                self._paths.index(current) if current in self._paths else 0
            )
        else:
            self._text.setPlainText("No run logs found.")

    def _show_row(self, row: int) -> None:
        if not 0 <= row < len(self._paths):
            return
        self._matches = []
        self._match_index = -1
        self._text.setExtraSelections([])
        self._find_bar.set_result(0, 0)
        path = self._paths[row]
        if not path.is_file():
            self._text.setPlainText("Transcript unavailable for this run.")
            return
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self._text.setPlainText(f"Could not read {path}: {exc}")
            return
        self._text.setPlainText(strip_ansi(text))
        self._text.moveCursor(QTextCursor.MoveOperation.Start)
        for step in self._runs[row].failed_steps[:1]:
            # Open at the failure report, or at least at its Summary row.
            if not self._text.find(f"{step} failed:"):
                self._text.find(f"{step}: FAILED")
        if not self._find_bar.isHidden() and self._find_bar.query():
            self._find_from_start()

    def _open_find(self) -> None:
        self._find_bar.open()

    def _close_find(self) -> None:
        self._matches = []
        self._match_index = -1
        self._text.setExtraSelections([])
        self._text.setFocus()

    def _find_from_start(self) -> None:
        query = self._find_bar.query()
        if not self._find_bar.isHidden() and query:
            self._matches = find_text_matches(
                self._text.document(), query, self._find_bar.case_sensitive()
            )
        else:
            self._matches = []
        self._match_index = 0 if self._matches else -1
        self._apply_find()

    def _find_next(self) -> None:
        self._step_find(1)

    def _find_prev(self) -> None:
        self._step_find(-1)

    def _step_find(self, delta: int) -> None:
        if self._find_bar.isHidden() or not self._find_bar.query():
            return
        if not self._matches:
            self._find_from_start()
            return
        self._match_index = (self._match_index + delta) % len(self._matches)
        self._apply_find()

    def _apply_find(self) -> None:
        apply_text_matches(self._text, self._matches, self._match_index)
        self._find_bar.set_result(self._match_index, len(self._matches))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and not self._find_bar.isHidden():
            self._find_bar.close_bar()
            event.accept()
            return
        # Return in the find box searches again; the dialog must not take it as Close.
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._find.hasFocus():
            event.accept()
            return
        super().keyPressEvent(event)


class ReviewLogDialog(QDialog):
    """Browse the current run transcript and earlier saved runs."""

    def __init__(
        self,
        current: Path | None,
        *,
        runs_dir: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        apply_theme(self)
        self.setWindowTitle(f"{APP_NAME} — Logs")
        self.setMinimumSize(760, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)
        layout.addWidget(_make_header("Run logs", "Full transcripts of past update runs"))
        self._panel = RunLogsPanel(current, runs_dir=runs_dir)
        self._list = self._panel._list  # noqa: SLF001 — exposes the list for callers
        layout.addWidget(self._panel, 1)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)


class HistoryDialog(QDialog):
    """Dialog listing recent upgrade sessions parsed from pacman.log."""

    def __init__(
        self,
        sessions: list[UpgradeSession],
        parent: QDialog | None = None,
        *,
        runs_dir: Path | None = None,
    ) -> None:
        super().__init__(parent)
        apply_theme(self)
        self.setWindowTitle(f"{APP_NAME} — Update History")
        self.setMinimumSize(680, 460)
        self._sessions = list(reversed(sessions))  # newest first

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)
        layout.addWidget(
            _make_header(
                "Update history",
                "Past updates: pacman’s log and your in-app runs",
            )
        )

        self._tabs = QTabWidget()
        layout.addWidget(self._tabs, 1)
        system_tab = QWidget()
        system_layout = QVBoxLayout(system_tab)
        system_layout.setContentsMargins(0, 8, 0, 0)
        self._tabs.addTab(system_tab, "System log")
        self._tabs.addTab(RunLogsPanel(runs_dir=runs_dir), "Runs")

        body = QHBoxLayout()
        body.setSpacing(12)

        self._list = QListWidget()
        for index, session in enumerate(self._sessions):
            label = (
                f"{session.started.strftime('%Y-%m-%d %H:%M')} — "
                f"{_session_summary(session.counts())}"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, index)
            self._list.addItem(item)
        self._list.currentRowChanged.connect(self._on_row_changed)
        body.addWidget(self._list, 1)

        self._detail = QTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        body.addWidget(self._detail, 2)

        system_layout.addLayout(body, 1)

        if self._sessions:
            self._list.setCurrentRow(0)
        else:
            tokens = colors()
            self._detail.setHtml(
                f'<span style="color:{tokens["muted"]}">'
                "No recorded upgrade sessions found.</span>"
            )

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

    def _on_row_changed(self, row: int) -> None:
        if not 0 <= row < len(self._sessions):
            return
        tokens = colors()
        session = self._sessions[row]
        finished = (
            session.finished.strftime("%Y-%m-%d %H:%M")
            if session.finished
            else "(unknown)"
        )
        action_colors = {
            "upgraded": tokens["accent"],
            "downgraded": tokens.get("warning", tokens["text"]),
            "installed": tokens["success"],
            "reinstalled": tokens["text"],
            "removed": tokens["danger"],
        }
        lines = [
            f'<span style="color:{tokens["muted"]}">Started '
            f"{session.started.strftime('%Y-%m-%d %H:%M')} — Finished {finished}</span>",
            "",
        ]
        for change in session.changes:
            color = action_colors.get(change.action, tokens["text"])
            if change.action in {"upgraded", "downgraded"}:
                text = (
                    f"{change.action} {change.name} "
                    f"({change.old_version} → {change.new_version})"
                )
            elif change.action == "removed":
                text = f"removed {change.name} ({change.old_version})"
            else:
                text = f"{change.action} {change.name} ({change.new_version})"
            lines.append(f'<span style="color:{color}">{text}</span>')
        self._detail.setHtml("<br>".join(lines))


def _session_summary(counts: dict[str, int]) -> str:
    """One-line action counts, keeping the historical three and adding the rest."""
    parts = [
        f"{counts.get('upgraded', 0)} upgraded",
        f"{counts.get('installed', 0)} installed",
        f"{counts.get('removed', 0)} removed",
    ]
    if counts.get("downgraded"):
        parts.append(f"{counts['downgraded']} downgraded")
    if counts.get("reinstalled"):
        parts.append(f"{counts['reinstalled']} reinstalled")
    return ", ".join(parts)


# What each copied maintenance command does, in one line, so the button that
# copies it is not a leap of faith.
_KIND_NOTES: Mapping[str, str] = {
    "orphans": "Removes the packages that nothing depends on.",
    "pacnew": "Walks through each .pacnew and .pacsave file so you can merge it.",
    "cache": "Keeps the last three versions of each package in the cache.",
}
_DETAIL_LINES = 6
_COPIED_FOR_MS = 2000


def _finding_card(
    finding: MaintenanceFinding, copy_command: Callable[[str, QPushButton], None]
) -> QFrame:
    """One finding as a card: what it is, what it involves, and the command for it."""
    muted = colors()["muted"]

    def muted_line(text: str) -> QLabel:
        return QLabel(f'<span style="color:{muted}">{text}</span>')

    card = QFrame()
    tag_card(card)
    row = QHBoxLayout(card)
    row.setContentsMargins(12, 10, 12, 10)
    row.setSpacing(12)
    text = QVBoxLayout()
    text.setSpacing(2)
    title = QLabel(html.escape(finding.summary))
    title_font = title.font()
    title_font.setBold(True)
    title.setFont(title_font)
    text.addWidget(title)
    for item in finding.detail[:_DETAIL_LINES]:
        text.addWidget(muted_line(f"&nbsp;&nbsp;· {html.escape(item)}"))
    more = len(finding.detail) - _DETAIL_LINES
    if more > 0:
        text.addWidget(muted_line(f"&nbsp;&nbsp;… and {more} more"))
    note = _KIND_NOTES.get(finding.kind)
    if note:
        text.addWidget(muted_line(note))
    text.addStretch()
    row.addLayout(text, 1)
    if finding.command:
        button = QPushButton("Copy command")
        button.setToolTip(finding.command)
        button.clicked.connect(partial(copy_command, finding.command, button))
        row.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
    return card


class MaintenanceDialog(QDialog):
    """Dialog showing post-update maintenance findings, or that there are none.

    `_detail` holds the findings, so it exists only when there are some. Each
    one comes with the command that addresses it, copied on request and never
    run from here.
    """

    def __init__(
        self,
        findings: list[MaintenanceFinding],
        parent: QDialog | None = None,
    ) -> None:
        super().__init__(parent)
        apply_theme(self)
        self.setWindowTitle(f"{APP_NAME} — Maintenance")
        self.setMinimumSize(560, 400)
        tokens = colors()
        self._copied_button: QPushButton | None = None
        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.setInterval(_COPIED_FOR_MS)
        self._copied_timer.timeout.connect(self._restore_copy_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        if findings:
            layout.addWidget(
                _make_header(
                    "Maintenance suggested",
                    "Post-update cleanup worth running soon",
                )
            )
            self._detail = QWidget()
            rows = QVBoxLayout(self._detail)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(8)
            for finding in findings:
                rows.addWidget(_finding_card(finding, self._copy_command))
            rows.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setStyleSheet(
                "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
            )
            scroll.setWidget(self._detail)
            layout.addWidget(scroll, 1)
            layout.addWidget(
                QLabel(
                    f'<span style="color:{tokens["muted"]}">Uptray copies these commands for '
                    "a terminal. It never runs them.</span>"
                )
            )
        else:
            layout.addWidget(
                _make_header(f'<span style="color:{tokens["success"]}">All clean</span>')
            )
            layout.addWidget(
                _status_panel(
                    "done",
                    "No maintenance needed",
                    "No orphan packages and no unmerged .pacnew or .pacsave files, "
                    f"and the package cache is under {CACHE_WARN_BYTES // 1024**3} GiB.",
                ),
                1,
            )

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)

    def _copy_command(self, command: str, button: QPushButton) -> None:
        """Put the command on the clipboard; the button that did it says so for a moment."""
        clipboard = QApplication.clipboard()
        if clipboard is None:
            return
        clipboard.setText(command)
        self._restore_copy_button()
        self._copied_button = button
        button.setText("Copied")
        self._copied_timer.start()

    def _restore_copy_button(self) -> None:
        if self._copied_button is not None:
            self._copied_button.setText("Copy command")
            self._copied_button = None
        self._copied_timer.stop()
