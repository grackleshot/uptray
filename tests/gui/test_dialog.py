"""Tests for the available-updates, history, and maintenance dialogs."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pytest

from uptray.core.history import PackageChange, UpgradeSession
from uptray.core.maintenance import MaintenanceFinding
from uptray.core.models import CheckResult, Update
from uptray.core.run_history import RunSummary

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QDialog, QPushButton, QTreeWidget  # noqa: E402

from uptray.core.topgrade_config import ONLY_STEP_FOR_SOURCE  # noqa: E402
from uptray.gui.dialog import (  # noqa: E402
    HistoryDialog,
    MaintenanceDialog,
    RunLogsPanel,
    UpdatesDialog,
)


def test_updates_dialog_groups_packages_by_source(qapp) -> None:  # noqa: ANN001
    """Users can see which sources failed alongside successful updates."""
    results = [
        CheckResult(
            source="pacman",
            updates=[Update("package", "1", "2", "pacman", branch="stable")],
        ),
        CheckResult(source="flatpak", error="remote unavailable"),
    ]
    dialog = UpdatesDialog(results)

    tree = dialog.findChild(QTreeWidget)
    assert tree is not None
    top_level = [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
    assert "pacman (1)" in top_level
    assert any("flatpak: check failed — remote unavailable" in label for label in top_level)

    package_item = tree.topLevelItem(0).child(0)
    assert package_item.text(0) == "package (stable)"
    assert package_item.text(1) == "1"
    assert package_item.text(2) == "2"


def _labels(widget: object) -> list[str]:
    """Every label's text as the user reads it, without rich-text markup."""
    from PySide6.QtWidgets import QLabel

    labels = widget.findChildren(QLabel)  # type: ignore[attr-defined]
    return [re.sub(r"<[^>]+>", "", label.text()) for label in labels]


def _buttons(dialog: QDialog) -> dict[str, QPushButton]:
    return {button.text(): button for button in dialog.findChildren(QPushButton)}


def test_updates_dialog_warns_about_failed_sources_above_the_list(qapp) -> None:  # noqa: ANN001
    results = [
        CheckResult(source="pacman", updates=[Update("package", "1", "2", "pacman")]),
        CheckResult(source="firmware", error="fwupdmgr timed out"),
    ]
    dialog = UpdatesDialog(results)

    texts = _labels(dialog)
    assert "1 source couldn't be checked" in texts
    assert "Updates from firmware may be missing." in texts
    # The updates that were found stay the primary action.
    buttons = _buttons(dialog)
    assert "Update now" in buttons and "Check again" not in buttons


def test_updates_dialog_names_every_failed_source(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog(
        [
            CheckResult(source="pacman", updates=[Update("package", "1", "2", "pacman")]),
            CheckResult(source="aur", error="paru failed"),
            CheckResult(source="firmware", error="fwupdmgr timed out"),
        ]
    )

    texts = _labels(dialog)
    assert "2 sources couldn't be checked" in texts
    assert "Updates from aur and firmware may be missing." in texts


def test_updates_dialog_without_updates_offers_recovery_not_update(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog([CheckResult(source="pacman", error="checkupdates: not found")])
    calls: list[str] = []
    dialog.set_on_check(lambda: calls.append("check"))
    dialog.set_on_settings(lambda: calls.append("settings"))

    buttons = _buttons(dialog)
    assert {"Check again", "Settings…", "Close"} <= set(buttons)
    assert "Update now" not in buttons and "Preview updates" not in buttons
    dialog._btn_check.click()
    dialog._btn_settings.click()
    assert calls == ["check", "settings"]
    assert not dialog.isVisible()


def test_updates_dialog_header_says_when_the_list_was_checked(qapp, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr("uptray.gui.dialog.time_ago", lambda _when: "4 min ago")
    checked = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    found = [CheckResult(source="pacman", updates=[Update("p", "1", "2", "pacman")])]

    with_time = UpdatesDialog(found, checked_at=checked)
    assert "pacman 1 · checked 4 min ago" in _labels(with_time)

    clean = UpdatesDialog([CheckResult("pacman")], checked_at=checked)
    assert "checked 4 min ago" in _labels(clean)

    without = UpdatesDialog(found)
    assert not any("checked" in text for text in _labels(without))


def _checked(minutes: int = 4) -> datetime:
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


def test_up_to_date_dialog_says_so_and_offers_only_a_new_check(qapp) -> None:  # noqa: ANN001
    """Nothing to list: a status instead of an empty tree, and no action without an object."""
    up_to_date = [CheckResult(source) for source in ("pacman", "aur", "flatpak", "firmware")]
    dialog = UpdatesDialog(up_to_date, checked_at=_checked())
    calls: list[str] = []
    dialog.set_on_check(lambda: calls.append("check"))
    dialog.show()

    texts = _labels(dialog)
    assert "You're up to date" in texts
    assert "Nothing to update" in texts
    assert "Uptray checked pacman, AUR, Flatpak and Firmware 4 min ago." in texts
    assert dialog._tree is None and dialog._filter is None  # nothing to filter or list
    assert set(_buttons(dialog)) == {"Check again", "Close"}

    dialog._btn_check.click()
    assert calls == ["check"]
    assert dialog.isVisible()  # it stays to show what the check finds
    dialog.close()


def test_up_to_date_dialog_without_a_check_time_leaves_the_time_out(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog([CheckResult("pacman"), CheckResult("aur")])

    texts = _labels(dialog)
    assert "You're up to date" in texts
    assert "Uptray checked pacman and AUR." in texts
    assert not any("checked " in text and "ago" in text for text in texts)


def test_up_to_date_dialog_keeps_the_reboot_banner(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog(
        [CheckResult("pacman"), CheckResult("reboot", [Update("kernel", "a", "b", "reboot")])],
        checked_at=_checked(),
    )

    texts = _labels(dialog)
    assert "You're up to date" in texts
    assert "Reboot required" in texts
    assert set(_buttons(dialog)) == {"Check again", "Close"}


def test_dialog_before_the_first_check_offers_check_now(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog([])
    calls: list[str] = []
    dialog.set_on_check(lambda: calls.append("check"))

    texts = _labels(dialog)
    assert "Not checked yet" in texts
    assert "No check has run yet" in texts
    buttons = _buttons(dialog)
    assert set(buttons) == {"Check now", "Close"}
    buttons["Check now"].click()
    assert calls == ["check"]


def test_dialog_with_no_package_sources_points_to_settings(qapp) -> None:  # noqa: ANN001
    dialog = UpdatesDialog([CheckResult("reboot")], checked_at=_checked())
    fired: list[str] = []
    dialog.set_on_settings(lambda: fired.append("settings"))
    dialog.set_on_check(lambda: fired.append("check"))

    texts = _labels(dialog)
    assert "No package sources checked" in texts
    assert "Nothing to check" in texts
    buttons = _buttons(dialog)
    assert set(buttons) == {"Settings…", "Close"}
    buttons["Settings…"].click()
    assert fired == ["settings"]


@pytest.mark.parametrize(
    ("waiting", "title", "headline"),
    [
        (None, "Checking for updates…", "Looking for updates"),
        ("offline", "Waiting for network", "Uptray is offline"),
        ("update", "Update in progress", "An update is running"),
    ],
)
def test_dialog_waiting_for_a_check_offers_only_close(qapp, waiting, title, headline) -> None:  # noqa: ANN001
    dialog = UpdatesDialog([])

    dialog.show_checking(waiting)

    texts = _labels(dialog)
    assert title in texts
    assert headline in texts
    assert set(_buttons(dialog)) == {"Close"}


def test_dialog_follows_a_check_in_place(qapp) -> None:  # noqa: ANN001
    found = [CheckResult("pacman", [Update("linux", "1", "2", "pacman")])]
    dialog = UpdatesDialog(found)
    dialog.show()
    dialog._filter.setText("lin")
    old_list = dialog._content
    assert old_list is not None

    dialog.show_checking()

    assert dialog.findChild(QTreeWidget) is None  # the old list leaves the window at once
    assert dialog._filter is None and dialog._tree is None
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    from shiboken6 import isValid

    assert not isValid(old_list)  # and is freed on the next turn of the event loop

    dialog.show_results(found, checked_at=_checked())
    assert dialog._filter is not None and dialog._filter.text() == "lin"  # typed text survives
    assert dialog._tree is not None and not dialog._tree.isHidden()
    buttons = set(_buttons(dialog))
    assert {"Preview updates", "Update now", "Close"} <= buttons
    assert not buttons & {"Check now", "Check again", "Settings…"}  # nothing left from before
    assert dialog.focusWidget() is dialog._filter
    dialog.close()


def test_check_again_replaces_the_content_from_inside_the_click(qapp) -> None:  # noqa: ANN001
    """The clicked button leaves the window while its own click is still being handled."""
    dialog = UpdatesDialog([CheckResult("pacman")], checked_at=_checked())
    dialog.show()
    dialog.set_on_check(dialog.show_checking)  # the tray answers synchronously
    old = dialog._content
    assert old is not None

    dialog._btn_check.click()

    assert dialog._btn_check is None  # the waiting state has no such button
    assert dialog._btn_close is not None and dialog._btn_close.isVisible()
    assert dialog._retired == [old]  # alive until the event loop gets control
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    from shiboken6 import isValid

    assert not isValid(old)
    assert dialog._retired == []
    dialog.close()


def test_updates_dialog_double_click_opens_upstream_url(
    qapp, monkeypatch  # noqa: ANN001
) -> None:
    opened: list[str] = []

    monkeypatch.setattr(
        "uptray.gui.dialog.open_url", lambda url: opened.append(url)
    )
    results = [
        CheckResult(source="aur", updates=[Update("paru-bin", "1", "2", "aur")]),
    ]
    dialog = UpdatesDialog(results)
    dialog._tree.itemActivated.emit(dialog._tree.topLevelItem(0).child(0), 0)

    assert opened == ["https://aur.archlinux.org/packages/paru-bin/"]


def test_updates_dialog_copy_list_uses_shared_formatter(
    qapp, monkeypatch  # noqa: ANN001
) -> None:
    copied: list[str] = []

    class FakeClipboard:
        def setText(self, text: str) -> None:  # noqa: N802
            copied.append(text)

    monkeypatch.setattr(
        "PySide6.QtWidgets.QApplication.clipboard",
        staticmethod(lambda: FakeClipboard()),
    )
    results = [
        CheckResult(source="pacman", updates=[Update("pkg", "1.0", "2.0", "pacman")]),
    ]
    dialog = UpdatesDialog(results)

    dialog._copy_list()

    assert copied == ["pacman (1)\n  pkg 1.0 → 2.0"]


def _session() -> UpgradeSession:
    started = datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc)
    return UpgradeSession(
        started=started,
        finished=started,
        changes=[
            PackageChange("upgraded", "firefox", "130.0", "130.1"),
            PackageChange("installed", "newpkg", "", "1.0"),
        ],
    )


def test_history_dialog_lists_sessions_newest_first(qapp) -> None:  # noqa: ANN001
    dialog = HistoryDialog([_session()])

    labels = [dialog._list.item(i).text() for i in range(dialog._list.count())]
    assert labels == ["2026-11-05 09:00 — 1 upgraded, 1 installed, 0 removed"]
    assert "upgraded firefox (130.0 → 130.1)" in dialog._detail.toPlainText()
    assert "installed newpkg (1.0)" in dialog._detail.toPlainText()


def test_history_dialog_shows_downgrade_and_reinstall(qapp) -> None:  # noqa: ANN001
    started = datetime(2026, 11, 6, 10, 0, tzinfo=timezone.utc)
    session = UpgradeSession(
        started=started,
        finished=started,
        changes=[
            PackageChange("downgraded", "mesa", "24.1.0-1", "24.0.1-1"),
            PackageChange("reinstalled", "bash", "", "5.2.026-1"),
        ],
    )
    dialog = HistoryDialog([session])

    label = dialog._list.item(0).text()
    assert "1 downgraded" in label
    assert "1 reinstalled" in label
    detail = dialog._detail.toPlainText()
    assert "downgraded mesa (24.1.0-1 → 24.0.1-1)" in detail
    assert "reinstalled bash (5.2.026-1)" in detail


def test_history_dialog_empty_state(qapp) -> None:  # noqa: ANN001
    dialog = HistoryDialog([])

    assert dialog._detail.toPlainText() == "No recorded upgrade sessions found."


def test_maintenance_dialog_lists_findings_with_their_commands(qapp) -> None:  # noqa: ANN001
    """The dialog used to list findings and offer only Close."""
    from PySide6.QtWidgets import QApplication

    findings = [
        MaintenanceFinding(
            kind="orphans",
            summary="2 orphan packages installed",
            detail=["foo", "bar"],
            command="sudo pacman -Rs $(pacman -Qdtq)",
        ),
        MaintenanceFinding(
            kind="cache", summary="Package cache is 4.2 GiB", command="sudo paccache -r"
        ),
    ]
    dialog = MaintenanceDialog(findings)

    texts = _labels(dialog)
    assert "2 orphan packages installed" in texts
    assert "&nbsp;&nbsp;· foo" in texts
    assert "Removes the packages that nothing depends on." in texts
    copy_buttons = [b for b in dialog.findChildren(QPushButton) if b.toolTip()]
    assert [button.toolTip() for button in copy_buttons] == [
        "sudo pacman -Rs $(pacman -Qdtq)",
        "sudo paccache -r",
    ]

    copy_buttons[0].click()
    clipboard = QApplication.clipboard()
    assert clipboard is not None
    assert clipboard.text() == "sudo pacman -Rs $(pacman -Qdtq)"
    assert copy_buttons[0].text() == "Copied"
    assert copy_buttons[1].text() == "Copy command"
    dialog._copied_timer.stop()
    dialog._restore_copy_button()
    assert copy_buttons[0].text() == "Copy command"

    many = [f"orphan-{index}" for index in range(14)]
    long_dialog = MaintenanceDialog(
        [MaintenanceFinding("orphans", "14 orphan packages installed", many, "sudo pacman -Rs")]
    )
    long_texts = _labels(long_dialog)
    assert "orphan-5" in [text.replace("&nbsp;&nbsp;· ", "") for text in long_texts]
    assert not any("orphan-6" in text for text in long_texts)  # six lines, then a count
    assert "&nbsp;&nbsp;… and 8 more" in long_texts


def test_maintenance_dialog_clean_state(qapp) -> None:  # noqa: ANN001
    """A clean system gets a status and the facts behind it, not an empty pane."""
    dialog = MaintenanceDialog([])

    texts = _labels(dialog)
    assert "All clean" in texts
    assert "No maintenance needed" in texts
    assert (
        "No orphan packages and no unmerged .pacnew or .pacsave files, "
        "and the package cache is under 2 GiB."
    ) in texts
    assert not hasattr(dialog, "_detail")
    assert not [b for b in dialog.findChildren(QPushButton) if b.text() == "Copy command"]
    assert set(_buttons(dialog)) == {"Close"}


def test_history_dialog_has_runs_tab_with_clean_text(qapp, tmp_path) -> None:  # noqa: ANN001
    (tmp_path / "20261105T090000Z-1-1.log").write_text(
        "\x1b[1m── 12:00:00 - Summary ────\x1b[0m\n"
    )
    dialog = HistoryDialog([], runs_dir=tmp_path)

    assert [dialog._tabs.tabText(i) for i in range(dialog._tabs.count())] == [
        "System log",
        "Runs",
    ]
    runs = dialog._tabs.widget(1)
    assert runs._list.count() == 1
    assert "Summary" in runs._text.toPlainText()
    assert "\x1b" not in runs._text.toPlainText()


def test_saved_failure_is_visible_even_when_transcript_is_missing(
    qapp, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    summary = RunSummary(
        path=tmp_path / "missing.log", started=datetime.now(timezone.utc), duration_s=15,
        scope="Preview Flatpak", outcome="failed", returncode=2, failed_steps=("Flatpak",),
        transcript_incomplete=True,
    )
    monkeypatch.setattr("uptray.gui.dialog.list_runs", lambda _dir: [summary])
    runs = RunLogsPanel(runs_dir=tmp_path)
    label = runs._list.item(0).text()
    assert "Preview Flatpak · Failed (exit 2)" in label
    assert "Incomplete log" in label
    assert "Transcript unavailable" in runs._text.toPlainText()


def _only_dialog(source: str) -> tuple[UpdatesDialog, list[list[str]]]:
    dialog = UpdatesDialog([CheckResult(source=source, updates=[Update("p", "1", "2", source)])])
    calls: list[list[str]] = []
    dialog.set_on_run_only(calls.append)
    return dialog, calls


@pytest.mark.parametrize(
    ("source", "step"), [("pacman", "system"), ("aur", "system"), ("flatpak", "flatpak")]
)
def test_updates_dialog_run_only_passes_topgrade_step(qapp, source, step) -> None:  # noqa: ANN001
    dialog, calls = _only_dialog(source)
    assert ONLY_STEP_FOR_SOURCE[source] == step
    dialog._run_only(step)
    assert calls == [["--only", step]]


def test_updates_dialog_size_is_remembered(qapp) -> None:  # noqa: ANN001
    first, _ = _only_dialog("pacman")
    first.resize(1000, 700)  # well above the minimum, so nothing clamps it
    first.done(0)
    second, _ = _only_dialog("pacman")
    assert (second.width(), second.height()) == (1000, 700)


def test_updates_dialog_ctrl_f_focuses_filter(qapp) -> None:  # noqa: ANN001
    dialog, _ = _only_dialog("pacman")
    dialog.show()
    dialog._tree.setFocus()
    shortcut = dialog.findChild(QShortcut)
    assert shortcut is not None
    assert shortcut.key() == QKeySequence(QKeySequence.StandardKey.Find)
    shortcut.activated.emit()
    assert dialog.focusWidget() is dialog._filter
    dialog.close()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_enter_in_filter_keeps_dialog_open(qapp, key) -> None:  # noqa: ANN001
    dialog, scoped_runs = _only_dialog("flatpak")
    runs: list[str] = []
    dialog.set_on_run(lambda: runs.append("update"))
    dialog.set_on_preview(lambda: runs.append("preview"))
    dialog.show()
    dialog._focus_filter()
    QTest.keyClicks(dialog._filter, "p")
    QTest.keyClick(dialog._filter, key)
    assert dialog.isVisible()
    assert not runs and not scoped_runs
    dialog.close()


def test_keyboard_source_action_uses_selected_visible_scope(qapp) -> None:  # noqa: ANN001
    dialog, calls = _only_dialog("flatpak")
    dialog.show()
    tree = dialog._tree
    tree.setFocus()
    QTest.keyClick(tree, Qt.Key.Key_Home)
    assert tree.currentItem().text(0) == "flatpak (1)"
    assert dialog._btn_source.text() == "Update Flatpak"
    dialog._filter.setText("no match")
    assert not dialog._btn_source.isEnabled()
    dialog._filter.clear()
    tree.setFocus()
    QTest.keyClick(tree, Qt.Key.Key_Tab)
    assert dialog.focusWidget() is dialog._btn_source
    QTest.keyClick(dialog._btn_source, Qt.Key.Key_Return)
    assert calls == [["--only", "flatpak"]]
    assert not dialog.isVisible()


@pytest.mark.parametrize(
    ("total", "error", "expected"),
    [
        (1, None, "1 update available"),
        (3, None, "3 updates available"),
        (0, "boom", "Some sources couldn't be checked"),
        (0, None, "You're up to date"),
    ],
)
def test_updates_title(total: int, error: str | None, expected: str) -> None:
    from uptray.core.models import CheckResult
    from uptray.gui.dialog import _updates_title

    assert _updates_title(total, [CheckResult(source="pacman", error=error)]) == expected


def test_run_log_opens_at_the_failure_and_finds_text(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.run_metadata import RunMetadata, metadata_path, save_metadata
    from uptray.gui.dialog import ReviewLogDialog

    runs = tmp_path / "runs"
    runs.mkdir()
    log = runs / "20261117T120000Z-1-1.log"
    log.write_text(
        "── System update ──\n" + "checking boom-free package\n" * 300
        + "── Flatpak ──\nFlatpak failed: boom\nlater boom\n",
        encoding="utf-8",
    )
    now = datetime.now(timezone.utc)
    save_metadata(metadata_path(log), RunMetadata(
        path=log, scope="Full update", started=now, finished=now, returncode=1,
        cancelled=False, transcript_incomplete=False, failed_steps=("Flatpak",),
    ))
    dialog = ReviewLogDialog(None, runs_dir=runs)
    dialog.show()
    panel = dialog._panel

    assert panel._text.textCursor().selectedText() == "Flatpak failed:"

    shortcut = panel.findChild(QShortcut)
    assert shortcut is not None
    assert shortcut.key() == QKeySequence(QKeySequence.StandardKey.Find)
    shortcut.activated.emit()
    assert dialog.focusWidget() is panel._find
    QTest.keyClicks(panel._find, "later boom")
    assert panel._text.textCursor().selectedText() == "later boom"
    panel._find.setText("boom")
    first = panel._text.textCursor().position()
    QTest.keyClick(panel._find, Qt.Key.Key_Return)
    assert panel._text.textCursor().selectedText() == "boom"
    assert panel._text.textCursor().position() != first
    assert dialog.isVisible()  # Return searches again instead of closing the dialog
    dialog.close()


def test_review_log_find_bar_highlights_counts_and_closes(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.gui.find_bar import FindBar

    runs = tmp_path / "runs"
    runs.mkdir()
    log = runs / "20261117T120000Z-1-1.log"
    log.write_text("needle one\nneedle two\nneedle three\n", encoding="utf-8")
    panel = RunLogsPanel(runs_dir=runs)
    panel.resize(700, 400)
    panel.show()
    assert panel._find_bar.isHidden()

    shortcut = panel.findChild(QShortcut)
    assert shortcut is not None
    shortcut.activated.emit()
    assert not panel._find_bar.isHidden()
    assert panel.focusWidget() is panel._find

    QTest.keyClicks(panel._find, "needle")
    assert panel._find_bar.count_label.text() == "1 of 3"
    assert len(panel._text.extraSelections()) == 3
    assert panel._text.textCursor().selectedText() == "needle"

    QTest.keyClick(panel._find, Qt.Key.Key_Return)
    assert panel._find_bar.count_label.text() == "2 of 3"
    QTest.keyClick(panel._find, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert panel._find_bar.count_label.text() == "1 of 3"

    panel._find_bar.case_button.click()
    assert panel._find_bar.count_label.text() == "1 of 3"

    QTest.keyClick(panel._find, Qt.Key.Key_Escape)
    assert panel._find_bar.isHidden()
    assert panel.focusWidget() is panel._text
    assert panel._text.extraSelections() == []
    assert panel.findChild(FindBar) is panel._find_bar
