"""Tests for the settings dialog."""

from __future__ import annotations

import pytest

import uptray.core.autostart as autostart
from uptray.core.models import (
    Config,
    CustomCommandConfig,
    NotificationConfig,
    SourceConfig,
    TrayConfig,
)

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QDialog  # noqa: E402

from uptray.gui.settings import SettingsDialog  # noqa: E402


def _sample_config() -> Config:
    return Config(
        check_interval=1800,
        terminals=["konsole", "kitty"],
        sources={"pacman": SourceConfig(True), "aur": SourceConfig(False)},
        notifications=NotificationConfig(
            enabled=True,
            quiet_hours_start=23,
            quiet_hours_end=7,
            sound=False,
        ),
        tray=TrayConfig(click_action="show_updates", snooze_hours=2),
        custom_commands=[
            CustomCommandConfig(name="my-check", command=["check"], enabled=True)
        ],
    )


def test_settings_roundtrip_preserves_values(qapp) -> None:  # noqa: ANN001
    cfg = _sample_config()
    dialog = SettingsDialog(cfg)

    assert dialog.get_config() == cfg


def test_settings_edits_apply(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())

    dialog._interval.setValue(60)
    dialog._terminals.setText("alacritty, xterm")
    dialog._notifications_sound.setChecked(True)
    dialog._quiet_start.setCurrentIndex(0)  # (off)
    dialog._quiet_end.setCurrentIndex(0)
    dialog._icon_style.setCurrentIndex(1)  # colorblind
    dialog._run_mode.setCurrentIndex(1)  # verbose
    dialog._source_boxes["aur"].setChecked(True)
    dialog._source_boxes["pacman"].setChecked(False)
    dialog._custom_boxes["my-check"].setChecked(False)

    edited = dialog.get_config()

    assert edited.check_interval == 3600
    assert edited.terminals == ["alacritty", "xterm"]
    assert edited.notifications.sound is True
    assert edited.notifications.quiet_hours_start is None
    assert edited.notifications.quiet_hours_end is None
    assert edited.tray.icon_style == "colorblind"
    assert edited.run_mode == "verbose"
    assert edited.sources["pacman"].enabled is False
    assert edited.sources["aur"].enabled is True
    assert edited.custom_commands[0].enabled is False
    # Untouched tray settings survive.
    assert edited.tray.click_action == "show_updates"


def test_click_action_choices_use_the_tray_menu_vocabulary(qapp) -> None:  # noqa: ANN001
    """Two behaviours, named the way the tray menu names them.

    "Default (view updates)" was a third choice that behaved exactly like
    "View updates dialog".
    """
    dialog = SettingsDialog(_sample_config())
    box = dialog._click_action
    choices = {box.itemData(i): box.itemText(i) for i in range(box.count())}

    assert choices == {"show_updates": "View updates", "run_topgrade": "Update now"}


def test_stored_default_click_action_reads_as_view_updates(qapp) -> None:  # noqa: ANN001
    """A config that still says "default" opens on the choice it always meant."""
    dialog = SettingsDialog(Config())  # TrayConfig.click_action == "default"

    assert dialog._click_action.currentText() == "View updates"
    assert dialog.get_config().tray.click_action == "show_updates"


def test_all_builtin_sources_have_checkboxes(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())

    assert {"pacman", "aur", "flatpak", "firmware", "reboot"} <= set(dialog._source_boxes)
    assert dialog._source_boxes["firmware"].isChecked()
    dialog._source_boxes["reboot"].setChecked(False)
    assert dialog.get_config().sources["reboot"].enabled is False


def test_restore_defaults_repopulates(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())

    dialog._populate(Config())

    assert dialog._interval.value() == Config().check_interval // 60
    assert dialog._source_boxes["aur"].isChecked()
    assert dialog._quiet_start.currentData() is None


def test_interval_shown_in_minutes(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())

    assert dialog._interval.value() == 30
    dialog._interval.setValue(45)
    assert dialog.get_config().check_interval == 2700


def test_invalid_quiet_hours_hold_save(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Save used to accept quiet hours that would silently do nothing."""
    dest = tmp_path / "autostart"
    monkeypatch.setattr(autostart, "AUTOSTART_DIR", dest)
    monkeypatch.setattr(autostart, "AUTOSTART_FILE", dest / "uptray.desktop")
    dialog = SettingsDialog(_sample_config())  # 23 -> 7
    assert dialog._quiet_warning.isHidden()
    assert dialog._save.isEnabled()

    dialog._quiet_end.setCurrentIndex(dialog._quiet_start.currentIndex())  # 23 -> 23
    assert not dialog._quiet_warning.isHidden()
    assert not dialog._save.isEnabled()
    assert dialog._save.toolTip()  # the reason travels with the button
    dialog._autostart.setChecked(True)
    dialog.accept()
    assert not autostart.AUTOSTART_FILE.exists()  # a held Save applies nothing
    assert dialog.result() == QDialog.DialogCode.Rejected

    dialog._quiet_end.setCurrentIndex(0)  # one side off
    assert not dialog._save.isEnabled()

    dialog._quiet_start.setCurrentIndex(0)  # both off
    assert dialog._quiet_warning.isHidden()
    assert dialog._save.isEnabled()
    assert dialog._save.toolTip() == ""
    dialog.accept()
    assert autostart.AUTOSTART_FILE.exists()


def test_settings_has_three_pages_that_need_no_scrolling(qapp, qtbot) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.resize(dialog.sizeHint())

    tabs = dialog._tabs
    names = [tabs.tabText(i).replace("&&", "&") for i in range(tabs.count())]
    assert names == ["Checking", "Running", "Tray & alerts"]
    assert dialog.sizeHint().height() < 700  # fits an 864px-high screen with room to spare
    on_page = {
        dialog._interval: 0,
        dialog._source_boxes["pacman"]: 0,
        dialog._run_mode: 1,
        dialog._terminals: 1,  # the terminal is for running updates, not for checking
        dialog._click_action: 2,
        dialog._quiet_start: 2,
        dialog._autostart: 2,
    }
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        page = tabs.widget(index)
        # Laid out = the page fills its viewport (a taller page would keep its own height).
        qtbot.waitUntil(
            lambda page=page: page.verticalScrollBar().maximum() > 0
            or page.widget().height() == page.viewport().height()
        )
        assert page.verticalScrollBar().maximum() == 0
    for widget, index in on_page.items():
        assert tabs.widget(index).isAncestorOf(widget), (index, widget)


def test_pages_need_no_scrolling_under_other_fonts_too(qapp, qtbot) -> None:  # noqa: ANN001
    """The pages fit under Noto Sans by luck of its metrics. Under Liberation
    Sans and DejaVu Sans, Qt sized the scroll area shorter than its own content
    and the last row sat under a scrollbar."""
    from PySide6.QtGui import QFont, QFontDatabase

    installed = QFontDatabase.families()
    others = [
        family
        for family in ("Liberation Sans", "DejaVu Sans", "Arimo", "Ubuntu", "Cantarell")
        if family in installed
    ]
    if not others:
        pytest.skip("no other sans-serif font is installed")
    default = qapp.font()
    try:
        for family in others:
            qapp.setFont(QFont(family, 9))
            dialog = SettingsDialog(_sample_config())
            qtbot.addWidget(dialog)
            dialog.show()
            dialog.resize(dialog.sizeHint())

            tabs = dialog._tabs
            for index in range(tabs.count()):
                tabs.setCurrentIndex(index)
                page = tabs.widget(index)
                qtbot.waitUntil(
                    lambda page=page: page.verticalScrollBar().maximum() > 0
                    or page.widget().height() == page.viewport().height()
                )
                assert page.verticalScrollBar().maximum() == 0, (family, tabs.tabText(index))
            assert dialog.sizeHint().height() < 700, family
            dialog.close()
    finally:
        qapp.setFont(default)


def test_caption_sits_with_its_own_field(qapp, qtbot) -> None:  # noqa: ANN001
    """A caption is a few pixels under its control and a full row gap above the next."""
    dialog = SettingsDialog(_sample_config())
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.resize(dialog.sizeHint())
    top = lambda widget: widget.mapTo(dialog, QPoint(0, 0)).y()  # noqa: E731
    caption = dialog._interval.parentWidget().layout().itemAt(1).widget()
    next_control = dialog._source_boxes["pacman"]

    own_gap = top(caption) - (top(dialog._interval) + dialog._interval.height())
    next_gap = top(next_control) - (top(caption) + caption.height())

    assert own_gap <= 4
    assert next_gap >= own_gap * 3


def test_autostart_toggle_applies_on_accept(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    dest = tmp_path / "autostart"
    monkeypatch.setattr(autostart, "AUTOSTART_DIR", dest)
    monkeypatch.setattr(autostart, "AUTOSTART_FILE", dest / "uptray.desktop")
    dialog = SettingsDialog(_sample_config())
    assert not dialog._autostart.isChecked()

    dialog.accept()  # unchanged: nothing written
    assert not autostart.AUTOSTART_FILE.exists()

    dialog = SettingsDialog(_sample_config())
    dialog._autostart.setChecked(True)
    dialog.accept()
    assert autostart.AUTOSTART_FILE.exists()

    dialog = SettingsDialog(_sample_config())
    assert dialog._autostart.isChecked()
    dialog._autostart.setChecked(False)
    dialog.accept()
    assert not autostart.AUTOSTART_FILE.exists()


def test_restore_defaults_turns_autostart_off(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    dest = tmp_path / "autostart"
    monkeypatch.setattr(autostart, "AUTOSTART_DIR", dest)
    monkeypatch.setattr(autostart, "AUTOSTART_FILE", dest / "uptray.desktop")
    autostart.enable_autostart()
    dialog = SettingsDialog(_sample_config())
    assert dialog._autostart.isChecked()

    dialog._restore_defaults()

    assert not dialog._autostart.isChecked()
    dialog.accept()
    assert not autostart.AUTOSTART_FILE.exists()


def test_blank_terminals_field_saves_the_defaults(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(_sample_config())
    dialog._terminals.setText("  ,  ")

    assert dialog.get_config().terminals == list(Config().terminals)


def test_settings_keeps_hand_edited_interval_unless_changed(qapp) -> None:  # noqa: ANN001
    dialog = SettingsDialog(Config(check_interval=450))
    assert dialog.get_config().check_interval == 450

    dialog._interval.setValue(10)
    assert dialog.get_config().check_interval == 600
