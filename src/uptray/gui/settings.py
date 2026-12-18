"""Settings dialog exposing the TOML configuration graphically."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from uptray.core import autostart
from uptray.core.models import Config, SourceConfig
from uptray.gui.style import apply_theme, colors, role_font, set_primary

if TYPE_CHECKING:
    from collections.abc import Mapping

# Same verbs as the tray menu ("View updates", "Update now"). "default" is an
# older name for "show_updates" in config files; it is still read as such.
CLICK_ACTIONS = {"show_updates": "View updates", "run_topgrade": "Update now"}
ICON_STYLES = {"default": "Default", "colorblind": "Colorblind-safe"}
RUN_MODES = {"simple": "Simple", "verbose": "Verbose"}

_QUIET_WARNING = "Quiet hours need different start and end times, or both set to (off)."

# Plain-language descriptions for built-in update sources.
_SOURCE_LABELS: Mapping[str, str] = {
    "pacman": "Official Arch repositories (pacman)",
    "aur": "AUR helpers (paru, yay, pikaur)",
    "flatpak": "Flatpak apps & runtimes",
    "firmware": "Device firmware (fwupdmgr)",
    "reboot": "Reboot-required indicator",
}


def _caption(text: str) -> QLabel:
    """Small muted helper text explaining the setting above it."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setFont(role_font(label.font(), "caption"))
    label.setStyleSheet(f"color: {colors()['muted']};")
    label.setWordWrap(True)
    return label


def _field(
    control: QWidget,
    caption: str | None = None,
    *,
    spacing: int = 3,
    tail: QWidget | None = None,
) -> QWidget:
    """A control with its caption directly under it.

    The caption belongs to its own control: it sits a few pixels below that
    control and a full row gap above the next one.
    """
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    layout.addWidget(control)
    if caption:
        layout.addWidget(_caption(caption))
    if tail is not None:
        layout.addWidget(tail)
    return box


class _Page(QScrollArea):
    """A tab page that never asks for less height than its own content does.

    Qt's own size hint for a resizable scroll area can come out shorter than
    its content's: under Liberation Sans and DejaVu Sans, "Tray & alerts" asked
    for 336px around 368px of rows. The dialog then opened too short and the
    page grew a scrollbar over its last row. Under Noto Sans it did not, which
    is why this only showed up on CI.
    """

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        content = self.widget()
        if content is not None:
            hint.setHeight(max(hint.height(), content.sizeHint().height()))
        return hint


def _page() -> tuple[QScrollArea, QFormLayout]:
    """An empty tab page: a column of labels, each next to its own field.

    The page scrolls only on a screen too short to show it whole.
    """
    scroll = _Page()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setStyleSheet(
        "QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }"
    )
    content = QWidget()
    scroll.setWidget(content)
    outer = QVBoxLayout(content)
    outer.setContentsMargins(16, 16, 16, 14)
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setVerticalSpacing(14)
    outer.addLayout(form)
    # Spare height goes below the last row, never into the gaps between fields.
    outer.addStretch()
    return scroll, form


class SettingsDialog(QDialog):
    """Edit the uptray configuration without touching TOML."""

    def __init__(self, cfg: Config, parent: QDialog | None = None) -> None:
        super().__init__(parent)
        apply_theme(self)
        self.setWindowTitle("Uptray — Settings")
        self.setMinimumWidth(540)
        self._cfg = cfg
        self._source_boxes: dict[str, QCheckBox] = {}
        self._custom_boxes: dict[str, QCheckBox] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 12)
        root.setSpacing(12)
        # Three short pages instead of one long form, so nothing sits below the fold.
        self._tabs = QTabWidget()
        self._tabs.tabBar().setDrawBase(False)
        self._tabs.addTab(self._build_checking(), "Checking")
        self._tabs.addTab(self._build_running(), "Running")
        self._tabs.addTab(self._build_tray(), "Tray && alerts")
        root.addWidget(self._tabs, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        self._save = QPushButton("Save")
        self._save.setDefault(True)
        set_primary(self._save)
        buttons.addButton(self._save, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        # A bound method, not a lambda: Qt would hold a lambda capturing self, and so the dialog.
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(
            self._restore_defaults
        )
        root.addWidget(buttons)
        self._populate(cfg)
        wanted = self.sizeHint()
        available = self.screen().availableGeometry().height()
        self.resize(max(540, wanted.width()), min(wanted.height(), int(available * 0.9)))

    def _build_checking(self) -> QWidget:
        """Page: how often, and where, to look for updates."""
        page, form = _page()
        self._interval = QSpinBox()
        self._interval.setRange(5, 1440)
        self._interval.setSingleStep(5)
        self._interval.setSuffix(" min")
        form.addRow(
            "Check every",
            _field(self._interval, "How often updates are looked for (5–1440 minutes)."),
        )

        sources = QVBoxLayout()
        sources.setContentsMargins(0, 0, 0, 0)
        sources.setSpacing(6)
        for name in [*_SOURCE_LABELS, *sorted(set(self._cfg.sources) - set(_SOURCE_LABELS))]:
            box = QCheckBox(_SOURCE_LABELS.get(name, name).replace("&", "&&"))
            self._source_boxes[name] = box
            sources.addWidget(box)
        for custom in self._cfg.custom_commands:
            box = QCheckBox(f"custom: {custom.name.replace('&', '&&')}")
            self._custom_boxes[custom.name] = box
            sources.addWidget(box)
        source_list = QWidget()
        source_list.setLayout(sources)
        form.addRow(
            "Update sources",
            _field(
                source_list, "Places to look for updates. Untick a source to skip it.", spacing=8
            ),
        )
        return page

    def _build_running(self) -> QWidget:
        """Page: how an update is shown, and in which terminal it runs."""
        page, form = _page()
        self._run_mode = QComboBox()
        for value, label in RUN_MODES.items():
            self._run_mode.addItem(label, value)
        form.addRow(
            "Run mode",
            _field(
                self._run_mode,
                "Simple shows friendly step-by-step progress; "
                "Verbose shows the full terminal output.",
            ),
        )

        self._terminals = QLineEdit()
        self._terminals.setPlaceholderText("konsole, alacritty, kitty")
        form.addRow(
            "Terminal priority",
            _field(
                self._terminals,
                "Used only when xdg-terminal-exec and $TERMINAL are not available; "
                "tried in order.",
            ),
        )
        return page

    def _build_tray(self) -> QWidget:
        """Page: tray behaviour, notifications and autostart."""
        page, form = _page()
        self._click_action = QComboBox()
        for value, label in CLICK_ACTIONS.items():
            self._click_action.addItem(label, value)
        form.addRow("Left-click on tray icon", _field(self._click_action))

        self._snooze_hours = QSpinBox()
        self._snooze_hours.setRange(1, 24)
        self._snooze_hours.setSuffix(" h")
        form.addRow(
            "Snooze duration",
            _field(self._snooze_hours, "How long notifications stay silent after snoozing."),
        )

        self._icon_style = QComboBox()
        for value, label in ICON_STYLES.items():
            self._icon_style.addItem(label, value)
        form.addRow("Icon style", _field(self._icon_style))

        self._notifications_enabled = QCheckBox("Enable desktop notifications")
        form.addRow("", self._notifications_enabled)
        self._notifications_sound = QCheckBox("Play notification sound")
        form.addRow("", self._notifications_sound)

        quiet_row = QHBoxLayout()
        quiet_row.setSpacing(6)
        self._quiet_start = _hour_combo()
        self._quiet_end = _hour_combo()
        quiet_row.addWidget(self._quiet_start)
        quiet_row.addWidget(QLabel("to"))
        quiet_row.addWidget(self._quiet_end)
        quiet_row.addStretch()
        hours = QWidget()
        hours.setLayout(quiet_row)
        self._quiet_warning = QLabel(_QUIET_WARNING)
        self._quiet_warning.setWordWrap(True)
        self._quiet_warning.setStyleSheet(f"color: {colors().get('warning', '#d9a441')};")
        form.addRow(
            "Quiet hours",
            _field(
                hours,
                "During quiet hours, checks still run but nothing pops up. "
                "The end hour is not included: 23 to 7 stays quiet until 07:00.",
                tail=self._quiet_warning,
            ),
        )
        self._quiet_start.currentIndexChanged.connect(self._update_quiet_warning)
        self._quiet_end.currentIndexChanged.connect(self._update_quiet_warning)

        self._autostart_initial = autostart.AUTOSTART_FILE.exists()
        self._autostart = QCheckBox("Start the tray applet at login")
        self._autostart.setChecked(self._autostart_initial)
        form.addRow("", self._autostart)
        return page

    def _restore_defaults(self) -> None:
        """Reset the form, including autostart, which is off by default."""
        self._populate(Config())
        self._autostart.setChecked(False)

    def _populate(self, cfg: Config) -> None:
        """Fill every widget from cfg (also used by Restore Defaults)."""
        self._interval_s = cfg.check_interval
        self._interval.setValue(cfg.check_interval // 60)
        self._terminals.setText(", ".join(cfg.terminals))
        for name, box in self._source_boxes.items():
            box.setChecked(cfg.sources.get(name, SourceConfig()).enabled)
        enabled = {custom.name: custom.enabled for custom in cfg.custom_commands}
        for name, custom_box in self._custom_boxes.items():
            custom_box.setChecked(enabled.get(name, True))
        _select(self._run_mode, cfg.run_mode if cfg.run_mode in RUN_MODES else "simple")
        # A stored "default" is the same behaviour as "show_updates" and lands on it.
        _select(self._click_action, cfg.tray.click_action)
        self._snooze_hours.setValue(cfg.tray.snooze_hours)
        _select(self._icon_style, cfg.tray.icon_style)
        self._notifications_enabled.setChecked(cfg.notifications.enabled)
        self._notifications_sound.setChecked(cfg.notifications.sound)
        _select(self._quiet_start, cfg.notifications.quiet_hours_start)
        _select(self._quiet_end, cfg.notifications.quiet_hours_end)
        self._update_quiet_warning()

    def _quiet_hours_valid(self) -> bool:
        """Quiet hours do nothing when only one end is set, or when both are equal."""
        start = self._quiet_start.currentData()
        end = self._quiet_end.currentData()
        one_sided = (start is None) != (end is None)
        return not (one_sided or (start is not None and start == end))

    def _update_quiet_warning(self) -> None:
        """Explain quiet hours that would do nothing, and hold Save until they are fixed."""
        valid = self._quiet_hours_valid()
        self._quiet_warning.setVisible(not valid)
        self._save.setEnabled(valid)
        self._save.setToolTip("" if valid else _QUIET_WARNING)

    def accept(self) -> None:
        """Apply the autostart toggle (if changed), then close."""
        if not self._quiet_hours_valid():
            return  # the same reason Save is disabled
        if self._autostart.isChecked() != self._autostart_initial:
            try:
                if self._autostart.isChecked():
                    autostart.enable_autostart()
                else:
                    autostart.disable_autostart()
            except OSError as exc:
                QMessageBox.warning(self, "Autostart", f"Could not change autostart: {exc}")
        super().accept()

    def _interval_seconds(self) -> int:
        # Keep a hand-edited value that isn't whole minutes unless the user changed it.
        if self._interval.value() == self._interval_s // 60:
            return self._interval_s
        return self._interval.value() * 60

    def get_config(self) -> Config:
        """Build a new Config from the current widget state."""
        terminals = [term.strip() for term in self._terminals.text().split(",")]
        terminals = [term for term in terminals if term]
        if not terminals:
            terminals = list(Config().terminals)
        sources: dict[str, SourceConfig] = {}
        for name, box in self._source_boxes.items():
            existing = self._cfg.sources.get(name)
            if existing is None and box.isChecked():
                continue  # untouched default: keep the config file minimal
            sources[name] = replace(existing or SourceConfig(), enabled=box.isChecked())
        custom_commands = []
        for custom in self._cfg.custom_commands:
            custom_box: QCheckBox | None = self._custom_boxes.get(custom.name)
            if custom_box is None:
                custom_commands.append(custom)
                continue
            custom_commands.append(replace(custom, enabled=custom_box.isChecked()))
        return Config(
            check_interval=self._interval_seconds(),
            terminals=terminals,
            sources=sources,
            notifications=replace(
                self._cfg.notifications,
                enabled=self._notifications_enabled.isChecked(),
                sound=self._notifications_sound.isChecked(),
                quiet_hours_start=self._quiet_start.currentData(),
                quiet_hours_end=self._quiet_end.currentData(),
            ),
            tray=replace(
                self._cfg.tray,
                click_action=self._click_action.currentData(),
                snooze_hours=self._snooze_hours.value(),
                icon_style=self._icon_style.currentData(),
            ),
            custom_commands=custom_commands,
            run_mode=self._run_mode.currentData(),
        )


def _select(combo: QComboBox, value: object) -> None:
    """Select the item whose data equals value (first item if absent)."""
    combo.setCurrentIndex(max(0, combo.findData(value)))


def _hour_combo() -> QComboBox:
    """Combo box for a quiet-hours hour, with a disabled option."""
    combo = QComboBox()
    combo.addItem("(off)", None)
    for hour in range(24):
        combo.addItem(f"{hour:02d}:00", hour)
    return combo
