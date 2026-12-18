"""Tests for the system tray applet."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from uptray.core.models import CheckResult, Config, NotificationConfig, TrayConfig, Update

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytestqt.qtbot import QtBot

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QPalette  # noqa: E402

from uptray.gui.style import is_dark_theme  # noqa: E402
from uptray.gui.tray import APP_NAME, CheckThread, Tray  # noqa: E402


@pytest.fixture
def mock_cfg() -> Config:
    """Build a small configuration for tray tests."""
    return Config(
        tray=TrayConfig(click_action="show_updates", snooze_hours=1),
        notifications=NotificationConfig(enabled=True),
    )


@pytest.fixture
def tray(mock_cfg: Config, qapp, tmp_path) -> Tray:  # noqa: ANN001
    """Tray isolated from the real pacman dir and user state file."""
    return Tray(
        mock_cfg,
        pacman_db_dir=tmp_path / "no-pacman",
        debounce_ms=50,
        state_path=tmp_path / "state.json",
    )


class _FakeUpdatesDialog:
    """Stands in for the updates dialog and records what the tray shows it."""

    def __init__(
        self,
        sink: list[_FakeUpdatesDialog],
        results: list[CheckResult],
        checked_at: datetime | None,
        on_exec: Callable[[_FakeUpdatesDialog], None] | None,
    ) -> None:
        self.results = results
        self.checked_at = checked_at
        self.shown: list[tuple[object, ...]] = []
        self.callbacks: dict[str, Callable[..., object]] = {}
        self.brought_forward = 0
        self._on_exec = on_exec
        sink.append(self)

    def set_on_run(self, callback: Callable[[], None]) -> None:
        self.callbacks["run"] = callback

    def set_on_preview(self, callback: Callable[[], None]) -> None:
        self.callbacks["preview"] = callback

    def set_on_run_only(self, callback: Callable[[list[str]], None]) -> None:
        self.callbacks["run_only"] = callback

    def set_on_check(self, callback: Callable[[], None]) -> None:
        self.callbacks["check"] = callback

    def set_on_settings(self, callback: Callable[[], None]) -> None:
        self.callbacks["settings"] = callback

    def show_checking(self, waiting: str | None = None) -> None:
        self.shown.append(("checking", waiting))

    def show_results(
        self, results: list[CheckResult], checked_at: datetime | None = None
    ) -> None:
        self.shown.append(("results", results, checked_at))

    def showNormal(self) -> None:  # noqa: N802
        self.brought_forward += 1

    def raise_(self) -> None: ...

    def activateWindow(self) -> None:  # noqa: N802
        ...

    def exec(self) -> int:
        if self._on_exec is not None:
            self._on_exec(self)
        return 0

    def deleteLater(self) -> None:  # noqa: N802
        ...


def _fake_updates_dialog(
    monkeypatch: pytest.MonkeyPatch,
    on_exec: Callable[[_FakeUpdatesDialog], None] | None = None,
) -> list[_FakeUpdatesDialog]:
    """Swap the tray's updates dialog for a recording one; returns each it opens."""
    opened: list[_FakeUpdatesDialog] = []
    monkeypatch.setattr(
        "uptray.gui.tray.UpdatesDialog",
        lambda results, *, checked_at: _FakeUpdatesDialog(opened, results, checked_at, on_exec),
    )
    return opened


def test_tray_initialization(tray: Tray) -> None:
    """Build real Qt tray objects and expose the expected menu actions."""
    assert tray.toolTip() == APP_NAME
    assert tray.contextMenu() is not None
    action_labels = [action.text() for action in tray.contextMenu().actions()]
    assert "Idle" in action_labels
    assert "Check now" in action_labels
    assert "View updates" in action_labels
    assert "Update now" in action_labels
    assert "Update in terminal" in action_labels
    assert "Quit" in action_labels


def _snooze_labels(tray: Tray) -> list[str]:
    for action in tray.contextMenu().actions():
        if action.text() == "Snooze":
            menu = action.menu()
            assert menu is not None
            return [entry.text() for entry in menu.actions()]
    raise AssertionError("the tray menu has no Snooze submenu")


def test_snooze_submenu_uses_real_plurals_and_lists_the_setting_once(tray: Tray) -> None:
    """The configured duration is offered once, in the same words as its neighbours."""
    # The fixture sets snooze_hours = 1, which is also the fixed first entry.
    assert _snooze_labels(tray) == ["Snooze 1 hour", "Snooze until tomorrow"]

    tray._cfg.tray.snooze_hours = 4
    tray._build_menu()

    assert _snooze_labels(tray) == [
        "Snooze 1 hour",
        "Snooze 4 hours",
        "Snooze until tomorrow",
    ]


def _menu_rows(tray: Tray) -> list[str]:
    menu = tray.contextMenu()
    return [action.text() for action in menu.actions() if action.text() and action.isVisible()]


def test_snoozed_tray_offers_cancel_in_place_of_snooze(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Snooze row means the opposite while a snooze is on, and Check now says its price."""
    monkeypatch.setattr(tray, "_start_check", lambda **_kwargs: False)
    assert "Cancel snooze" not in _menu_rows(tray)
    assert "Check now" in _menu_rows(tray)

    tray._snooze(2)

    rows = _menu_rows(tray)
    assert "Snooze" not in rows
    assert "Cancel snooze" in rows
    assert "Check now (ends snooze)" in rows

    tray._action_cancel_snooze.trigger()

    assert tray._snooze_until is None
    rows = _menu_rows(tray)
    assert "Snooze" in rows and "Cancel snooze" not in rows
    assert "Check now" in rows


def test_tray_menu_rows_keep_their_places(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever a check found, the rows are the same and in the same order."""
    from uptray.core.arch_news import NewsItem

    monkeypatch.setattr("uptray.gui.tray.send_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    before = _menu_rows(tray)
    found = [
        CheckResult(
            source="pacman",
            updates=[Update("linux", "1", "2", "pacman"), Update("mesa", "1", "2", "pacman")],
        ),
        CheckResult(source="flatpak", updates=[Update("app", "1", "2", "flatpak")]),
    ]

    tray._on_check_done(
        found,
        news=[NewsItem("Title", "https://archlinux.org/news/x", datetime.now().astimezone())],
    )

    after = _menu_rows(tray)
    assert before == [
        "Idle",
        "Check now",
        "View updates",
        "Update now",
        "Update in terminal",
        "Preview updates",
        "Update history…",
        "Maintenance…",
        "Settings…",
        "Snooze",
        "Quit",
    ]
    # Only the status text changes, plus one row for the news once there is some.
    assert after == after[:1] + before[1:6] + ["Arch news"] + before[6:]
    assert after[0].startswith("3 updates available")
    assert not any(row.startswith(("pacman (", "flatpak (")) for row in after)


def test_snooze_logic_updates_status_and_timer(tray: Tray) -> None:
    """Snoozing records a target time, updates the menu, and arms its timer."""
    started = datetime.now().astimezone()

    tray._snooze(2)

    assert tray._snooze_until is not None
    assert started + timedelta(hours=2) <= tray._snooze_until
    assert abs((tray._snooze_until - datetime.now().astimezone()).total_seconds() - 7200) < 1
    assert tray._action_status.text().startswith("Snoozed until ")
    assert tray._snooze_timer.isActive()
    assert tray._snooze_timer.interval() == 7_200_000


def test_snooze_persists_and_restores(mock_cfg: Config, qapp, tmp_path) -> None:  # noqa: ANN001
    """Snooze and dedup state survive tray restarts via the state file."""
    state_path = tmp_path / "state.json"
    first = Tray(mock_cfg, pacman_db_dir=tmp_path / "db", state_path=state_path)
    first._notification_engine.prev_total = 5
    first._snooze(3)
    snooze_target = first._snooze_until

    second = Tray(mock_cfg, pacman_db_dir=tmp_path / "db", state_path=state_path)

    assert second._snooze_until == snooze_target
    assert second._snooze_timer.isActive()
    assert second._notification_engine.prev_total == 5


def test_is_snoozed_clears_expired_target(tray: Tray) -> None:
    """The tray recognizes active snoozes and clears expired targets."""
    assert tray._is_snoozed() is False
    tray._snooze(1)
    assert tray._is_snoozed() is True

    tray._snooze_until = datetime.now().astimezone() - timedelta(seconds=1)
    assert tray._is_snoozed() is False
    assert tray._snooze_until is None


def test_partial_check_failure_is_visible_in_status_and_tooltip(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The tray reports source failures even when another source found updates."""
    sent_notifications: list[dict[str, object]] = []

    def capture_notification(_results: list[CheckResult], **kwargs: object) -> None:
        sent_notifications.append(kwargs)

    monkeypatch.setattr("uptray.gui.tray.send_notification", capture_notification)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    results = [
        CheckResult(
            source="pacman",
            updates=[Update("package", "1", "2", "pacman")],
        ),
        CheckResult(source="flatpak", error="remote unavailable"),
    ]

    tray._on_check_done(results)

    assert tray._action_status.text().startswith("1 update available; 1 source failed")
    assert "1 source check failed" in tray.toolTip()
    assert [label for _, label in sent_notifications[0]["actions"]] == [
        "View updates",
        "Update now",
        "Snooze",
    ]


def test_notification_actions_dispatch_to_tray_commands(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []
    monkeypatch.setattr(tray, "_run_topgrade", lambda: called.append("run"))
    monkeypatch.setattr(tray, "_snooze", lambda hours: called.append(f"snooze:{hours}"))
    monkeypatch.setattr(tray, "_show_updates", lambda: called.append("view"))

    tray._on_notification_action("view_updates")
    tray._on_notification_action("run_topgrade")
    tray._on_notification_action("snooze")

    assert called == ["view", "run", "snooze:1"]


def test_reboot_sends_critical_notification_once(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages: list[tuple[str, str, str]] = []

    def capture_message(summary: str, body: str, **kwargs: object) -> None:
        urgency = str(kwargs.get("urgency"))
        messages.append((summary, body, urgency))

    monkeypatch.setattr("uptray.gui.tray.send_message", capture_message)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    reboot_result = CheckResult(
        source="reboot",
        updates=[Update("kernel", "6.6", "reboot required", "reboot")],
    )

    tray._on_check_done([reboot_result])
    tray._on_check_done([reboot_result])

    assert len(messages) == 1
    assert messages[0][0] == "Reboot required"
    assert messages[0][2] == "critical"
    # Icon reflects the reboot state with no package updates
    # (QImage cache keys are content-based).
    shown = tray.icon().pixmap(64, 64).toImage().cacheKey()
    expected = tray._icon_cache.reboot().pixmap(64, 64).toImage().cacheKey()
    assert shown == expected
    assert "No package sources checked" in tray._action_status.text()
    assert "No package sources checked" in tray.toolTip()
    assert "Reboot required" in tray._action_status.text()
    assert "Reboot required" in tray.toolTip()


def test_reboot_check_without_packages_keeps_idle_icon(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.send_message", lambda title, *_a: messages.append(title))
    opened = _fake_updates_dialog(monkeypatch)

    tray._on_check_done([CheckResult(source="reboot")])
    tray._show_updates()

    # The dialog answers "Nothing to check" itself; no balloon is needed.
    assert messages == []
    assert [dialog.results for dialog in opened] == [[CheckResult(source="reboot")]]
    assert "No package sources checked" in tray.toolTip()
    assert "System is up to date" not in tray.toolTip()
    assert tray.icon().cacheKey() == tray._icon_cache.idle().cacheKey()


def test_reboot_flag_resets_when_no_longer_pending(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("uptray.gui.tray.send_message", lambda *a, **k: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    reboot_result = CheckResult(
        source="reboot",
        updates=[Update("kernel", "6.6", "reboot required", "reboot")],
    )
    ok_result = CheckResult(source="pacman", updates=[])

    tray._on_check_done([reboot_result])
    assert tray._state.reboot_notified is True

    tray._on_check_done([ok_result])
    assert tray._state.reboot_notified is False


def test_maintenance_reminder_fires_after_updates_clear(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages: list[tuple[str, str]] = []

    def capture_message(summary: str, body: str, **_kwargs: object) -> None:
        messages.append((summary, body))

    monkeypatch.setattr("uptray.gui.tray.send_message", capture_message)

    from uptray.core.maintenance import MaintenanceFinding

    def fake_summary(**_kwargs: object) -> list[MaintenanceFinding]:
        return [MaintenanceFinding("orphans", "2 orphan package(s)", ["a", "b"])]

    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", fake_summary)

    with_updates = CheckResult(source="pacman", updates=[Update("pkg", "1", "2", "pacman")])
    done = CheckResult(source="pacman", updates=[])
    tray._on_check_done([with_updates])
    tray._on_check_done([done])

    assert len(messages) == 1
    assert messages[0][0] == "Post-update maintenance"
    assert "orphan" in messages[0][1]

    # Once per day: another cycle does not re-notify.
    tray._on_check_done([with_updates])
    tray._on_check_done([done])
    assert len(messages) == 1


def test_maintenance_reminder_follows_notification_settings(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    messages: list[str] = []
    monkeypatch.setattr(
        "uptray.gui.tray.send_message",
        lambda summary, body, **_kwargs: messages.append(summary),
    )
    from uptray.core.maintenance import MaintenanceFinding

    monkeypatch.setattr(
        "uptray.gui.tray.maintenance_summary",
        lambda **_kwargs: [MaintenanceFinding("orphans", "2 orphan package(s)", ["a"])],
    )
    with_updates = CheckResult(
        source="pacman", updates=[Update("pkg", "1", "2", "pacman")]
    )
    done = CheckResult(source="pacman", updates=[])

    tray._cfg.notifications.enabled = False
    tray._on_check_done([with_updates])
    tray._on_check_done([done])
    assert messages == []
    assert tray._state.maintenance_pending is True

    tray._cfg.notifications.enabled = True
    hour = datetime.now().hour
    tray._cfg.notifications.quiet_hours_start = hour
    tray._cfg.notifications.quiet_hours_end = (hour + 1) % 24
    tray._on_check_done([done])
    assert messages == []
    assert tray._state.maintenance_pending is True

    tray._cfg.notifications.quiet_hours_start = None
    tray._cfg.notifications.quiet_hours_end = None
    tray._on_check_done([done])
    assert messages == ["Post-update maintenance"]
    assert tray._state.maintenance_pending is False


def test_pending_maintenance_is_dropped_when_updates_return(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages: list[str] = []
    monkeypatch.setattr(
        "uptray.gui.tray.send_message", lambda summary, *_a, **_k: messages.append(summary)
    )
    from uptray.core.maintenance import MaintenanceFinding

    monkeypatch.setattr(
        "uptray.gui.tray.maintenance_summary",
        lambda **_kwargs: [MaintenanceFinding("orphans", "2 orphan package(s)", ["a"])],
    )
    tray._state.maintenance_pending = True
    tray._state.maintenance_body = "• old count"

    tray._on_check_done(
        [CheckResult(source="pacman", updates=[Update("pkg", "1", "2", "pacman")])]
    )

    assert messages == []
    assert tray._state.maintenance_pending is False


@pytest.mark.parametrize("restriction", ["disabled", "quiet hours", "snoozed"])
def test_automatic_maintenance_respects_notifications(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    restriction: str,
) -> None:
    from uptray.core.maintenance import MaintenanceFinding

    messages: list[str] = []
    maintenance_checks: list[int] = []

    def summary() -> list[MaintenanceFinding]:
        maintenance_checks.append(1)
        return [MaintenanceFinding("orphans", "2 orphan package(s)", ["a"])]

    monkeypatch.setattr("uptray.gui.tray.send_message", lambda title, *_a: messages.append(title))
    monkeypatch.setattr("uptray.gui.tray.send_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", summary)
    monkeypatch.setattr("uptray.gui.tray.is_quiet_hours", lambda *_a: restriction == "quiet hours")
    if restriction == "disabled":
        tray._cfg.notifications.enabled = False
    if restriction == "snoozed":
        tray._snooze(1)

    tray._on_check_done([CheckResult("pacman", [Update("pkg", "1", "2", "pacman")])])
    tray._on_check_done([CheckResult("pacman")])

    assert maintenance_checks == [1]
    assert messages == []
    assert tray._state.maintenance_pending is True
    assert tray._state.maintenance_check_date is None


@pytest.mark.parametrize("current_total", [0, 2])
def test_deferred_alert_uses_current_results(
    tray: Tray, monkeypatch: pytest.MonkeyPatch, current_total: int
) -> None:
    quiet = True
    notifications: list[tuple[list[CheckResult], str]] = []

    def capture(results: list[CheckResult], *, body: str = "", **_kw: object) -> None:
        notifications.append((results, body))

    monkeypatch.setattr("uptray.gui.tray.is_quiet_hours", lambda *_a: quiet)
    monkeypatch.setattr("uptray.gui.tray.send_notification", capture)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    tray._on_check_done([CheckResult("pacman", [Update("old", "1", "2", "pacman")])])
    assert notifications == []

    quiet = False
    updates = [Update(f"pkg-{i}", "1", "2", "flatpak") for i in range(current_total)]
    results = [CheckResult("flatpak", updates)]
    tray._on_check_done(results)

    if current_total:
        assert notifications == [(results, "2 updates currently available\n  flatpak: 2")]
    else:
        assert notifications == []
        assert "System is up to date" in tray.toolTip()


def test_news_menu_and_mark_read(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from uptray.core.arch_news import NewsItem

    opened: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.open_url", lambda url: opened.append(url))

    fresh = NewsItem(
        "Fresh news", "https://archlinux.org/news/fresh/", datetime.now() + timedelta(hours=1)
    )
    stale = NewsItem(
        "Old news", "https://archlinux.org/news/old/", datetime.now() - timedelta(days=30)
    )

    # First run with no marker: nothing is new.
    tray._on_check_done([], news=[fresh, stale])
    assert tray._news_new_count == 0

    # Mark read, then publish something newer: one new item.
    tray._news_items = [fresh, stale]
    tray._mark_news_read()
    newer = NewsItem(
        "Newer news", "https://archlinux.org/news/newer/", datetime.now() + timedelta(hours=2)
    )
    tray._on_check_done([], news=[newer, fresh, stale])

    assert tray._news_new_count == 1
    menu_labels = [action.text() for action in tray.contextMenu().actions()]
    assert "Arch news (1 new)" in menu_labels


def test_pacman_db_change_triggers_debounced_check(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    qapp,  # noqa: ANN001
) -> None:
    from PySide6.QtCore import QEventLoop, QTimer

    checks: list[int] = []
    monkeypatch.setattr(tray, "_start_check", lambda **_kw: checks.append(1))

    # Simulate the directoryChanged signal firing in bursts.
    tray._on_db_changed_signal("/var/lib/pacman/local")
    tray._on_db_changed_signal("/var/lib/pacman/local")

    loop = QEventLoop()
    QTimer.singleShot(150, loop.quit)
    loop.exec()

    assert checks == [1]  # debounced to a single check


def test_offline_check_defers_and_retries(
    mock_cfg: Config,
    qapp,  # noqa: ANN001
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tray = Tray(
        mock_cfg,
        pacman_db_dir=tmp_path / "no-pacman",
        state_path=tmp_path / "state.json",
        debounce_ms=10,
    )
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: False)

    tray._start_check()

    assert tray._action_status.text() == "Offline — waiting for network"
    assert tray._offline_retry.isActive()


def test_open_run_window_starts_new_run_after_finished(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[object] = []

    class FakeWindow:
        def shutdown(self) -> None: ...

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.is_active = False
            self.monitor_status_changed = type("S", (), {"connect": lambda *_a: None})()
            self.closed = type("S", (), {"connect": lambda *_a: None})()
            created.append(self)

        def isVisible(self) -> bool:  # noqa: N802
            return True

        def raise_(self) -> None:
            return None

        def activateWindow(self) -> None:  # noqa: N802
            return None

        def close(self) -> None:
            return None

        def deleteLater(self) -> None:  # noqa: N802
            return None

        def show(self) -> None:
            return None

    monkeypatch.setattr("uptray.gui.tray.RunWindow", FakeWindow)
    tray._run_window = FakeWindow()
    tray._open_run_window([])
    assert len(created) == 2


def _use_real_run_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Make the tray open real run windows that run a short script instead of topgrade."""
    from uptray.gui.run_window import RunWindow

    script = tmp_path / "done.sh"
    script.write_text("#!/bin/sh\necho done\n", encoding="utf-8")
    monkeypatch.setattr(
        "uptray.gui.tray.RunWindow",
        lambda cfg, **kw: RunWindow(
            cfg, command=["/bin/sh", str(script)], runs_dir=tmp_path / "runs", **kw
        ),
    )
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: False)


def _destroyed_count(*objects: object) -> list[bool]:
    destroyed: list[bool] = []
    for obj in objects:
        obj.destroyed.connect(lambda *_: destroyed.append(True))  # type: ignore[attr-defined]
    return destroyed


def _flush_deletes() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_replaced_run_window_is_destroyed_with_its_web_views(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    qtbot,  # noqa: ANN001
    tmp_path: Path,
) -> None:
    """Qt holds lambdas that capture the window; each leaked one kept two renderers."""
    from uptray.gui.terminal_widget import webengine_available

    _use_real_run_windows(monkeypatch, tmp_path)
    tray._open_run_window([])
    first = tray._run_window
    assert first is not None
    qtbot.waitUntil(lambda: not first.is_active, timeout=5000)
    views: list[object] = []
    if webengine_available():
        from PySide6.QtWebEngineWidgets import QWebEngineView

        views = list(first.findChildren(QWebEngineView))
        assert views
    destroyed = _destroyed_count(first, *views)

    tray._open_run_window([])
    _flush_deletes()

    assert tray._run_window is not first
    assert len(destroyed) == 1 + len(views)


def test_closing_a_finished_run_window_frees_it_without_another_run(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    qtbot,  # noqa: ANN001
    tmp_path: Path,
) -> None:
    _use_real_run_windows(monkeypatch, tmp_path)
    tray._open_run_window([])
    window = tray._run_window
    assert window is not None
    qtbot.waitUntil(lambda: not window.is_active, timeout=5000)
    destroyed = _destroyed_count(window)

    window.close()
    _flush_deletes()

    assert destroyed
    assert tray._run_window is None


def test_run_for_real_replaces_the_preview_from_its_own_button(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    qtbot,  # noqa: ANN001
    tmp_path: Path,
) -> None:
    """The preview's own click handler starts the run that deletes the preview."""
    _use_real_run_windows(monkeypatch, tmp_path)
    tray._preview_topgrade()
    preview = tray._run_window
    assert preview is not None
    qtbot.waitUntil(lambda: preview._btn_run_real.isVisible(), timeout=5000)
    destroyed = _destroyed_count(preview)

    preview._btn_run_real.click()
    _flush_deletes()

    run = tray._run_window
    assert destroyed
    assert run is not None and run is not preview
    assert run._scope == "Full update"
    qtbot.waitUntil(lambda: not run.is_active, timeout=5000)
    assert run._returncode == 0


@pytest.mark.parametrize("apply_fails", [False, True])
def test_closed_settings_dialog_is_destroyed(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    apply_fails: bool,
) -> None:
    import gc

    from PySide6.QtWidgets import QDialog

    from uptray.gui.settings import SettingsDialog

    destroyed: list[bool] = []

    def exec_and_watch(dialog: SettingsDialog) -> int:
        dialog.destroyed.connect(lambda *_: destroyed.append(True))
        return QDialog.DialogCode.Accepted.value

    def fail(_cfg: object) -> None:
        raise RuntimeError("could not save")

    monkeypatch.setattr(SettingsDialog, "exec", exec_and_watch)
    monkeypatch.setattr("uptray.gui.tray.save_config", lambda _cfg: None)
    if apply_fails:
        monkeypatch.setattr(tray, "_apply_config", fail)
        with pytest.raises(RuntimeError):
            tray._open_settings()
    else:
        tray._open_settings()
    gc.collect()
    _flush_deletes()

    assert destroyed


def test_open_run_window_reshows_hidden_running_window(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[object] = []

    class FakeWindow:
        def shutdown(self) -> None: ...

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.is_active = True
            self.reshown = False
            created.append(self)

        def showNormal(self) -> None:  # noqa: N802
            self.reshown = True

        def raise_(self) -> None:
            return None

        def activateWindow(self) -> None:  # noqa: N802
            return None

        def focus_pending_input(self) -> None:
            return None

    monkeypatch.setattr("uptray.gui.tray.RunWindow", FakeWindow)
    monkeypatch.setattr("uptray.gui.tray.QMessageBox.information", lambda *_a, **_k: None)
    tray._run_window = FakeWindow()

    tray._open_run_window([])

    assert len(created) == 1
    assert created[0].reshown  # type: ignore[attr-defined]


def test_active_run_is_visible_and_all_launch_actions_refocus_it(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QSystemTrayIcon

    calls: list[str] = []

    class FakeWindow(QObject):
        def shutdown(self) -> None: ...

        monitor_status_changed = Signal(str)
        closed = Signal()
        monitor_status = "Preparing update"
        is_active = True
        is_dry_run = False

        def __init__(self, *_a: object, **_kw: object) -> None:
            super().__init__()

        def show(self) -> None: ...

        def showNormal(self) -> None:  # noqa: N802
            calls.append("show")

        def raise_(self) -> None: ...

        def activateWindow(self) -> None: ...  # noqa: N802

        def focus_pending_input(self) -> None:
            calls.append("focus")

    monkeypatch.setattr("uptray.gui.tray.RunWindow", FakeWindow)
    monkeypatch.setattr(
        "uptray.gui.tray.launch_topgrade_in_terminal", lambda *_a: calls.append("launch")
    )
    monkeypatch.setattr(tray, "_show_updates", lambda: calls.append("updates"))
    assert not tray._action_open_run.isVisible()

    tray._run_topgrade()
    window = tray._run_window
    assert isinstance(window, FakeWindow)
    assert tray._action_open_run.isVisible()
    assert "Preparing update" in tray.toolTip()
    window.monitor_status = "Waiting for your answer"
    window.monitor_status_changed.emit(window.monitor_status)

    assert tray._action_status.text() == "Waiting for your answer"
    assert "Waiting for your answer" in tray.toolTip()
    tray._action_open_run.trigger()
    tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
    tray._run_topgrade_terminal()
    assert calls == ["show", "focus"] * 3
    assert tray.icon().cacheKey() == tray._icon_cache.checking().cacheKey()


def _two_updates() -> list[CheckResult]:
    packages = [Update("linux", "1", "2", "pacman"), Update("mesa", "1", "2", "pacman")]
    return [CheckResult(source="pacman", updates=packages)]


def _shown(tray: Tray) -> int:
    return tray.icon().cacheKey()


def test_tray_icon_follows_a_light_or_dark_switch(
    tray: Tray,
    qapp,  # noqa: ANN001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The icon is painted in the theme's tokens, so a theme change repaints it."""
    monkeypatch.setattr("uptray.gui.tray.send_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    tray._on_check_done(_two_updates())
    original = qapp.palette()
    other = QPalette(original)
    other.setColor(
        QPalette.ColorRole.Window, QColor("#eff0f1") if is_dark_theme() else QColor("#31363b")
    )
    try:
        qapp.setPalette(other)
        after = tray.icon().pixmap(64, 64).toImage()
        expected = tray._icon_cache.updates(2).pixmap(64, 64).toImage()
    finally:
        qapp.setPalette(original)

    assert after == expected
    assert after != tray._icon_cache.updates(2).pixmap(64, 64).toImage()  # restored theme


def test_icon_keeps_its_count_while_a_check_runs(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A periodic check does not replace the count with the clock and back."""
    monkeypatch.setattr("uptray.gui.tray.send_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: True)
    monkeypatch.setattr("uptray.gui.tray.CheckThread", lambda _cfg: _NoopCheckThread())
    tray._on_check_done(_two_updates())
    assert _shown(tray) == tray._icon_cache.updates(2).cacheKey()

    tray._start_check()

    assert _shown(tray) == tray._icon_cache.updates(2).cacheKey()


def test_first_check_shows_the_clock(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: True)
    monkeypatch.setattr("uptray.gui.tray.CheckThread", lambda _cfg: _NoopCheckThread())
    assert _shown(tray) == tray._icon_cache.idle().cacheKey()

    tray._start_check()

    assert _shown(tray) == tray._icon_cache.checking().cacheKey()


def test_preview_keeps_the_count_and_an_update_shows_the_clock(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A preview leaves the list true; an update in progress makes it stale."""
    from types import SimpleNamespace

    found = _two_updates()
    window = SimpleNamespace(is_active=True, is_dry_run=True)
    monkeypatch.setattr(tray, "_active_run", lambda: window)
    tray._last_check = datetime.now().astimezone()  # a state is known and still true
    tray._refresh_icon(2, False, found)
    assert _shown(tray) == tray._icon_cache.updates(2).cacheKey()

    window.is_dry_run = False
    tray._refresh_icon(2, False, found)
    assert _shown(tray) == tray._icon_cache.checking().cacheKey()


def test_verification_after_a_run_shows_the_clock_only_for_an_update(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(tray, "_start_check", lambda **_kwargs: False)
    tray._results = _two_updates()
    tray._last_check = datetime.now().astimezone()
    tray._run_window = SimpleNamespace(is_active=False, is_dry_run=True)
    try:
        tray._on_run_finished(0)
        assert tray._verifying
        assert _shown(tray) == tray._icon_cache.updates(2).cacheKey()

        tray._run_window = SimpleNamespace(is_active=False, is_dry_run=False)
        tray._on_run_finished(0)
        assert _shown(tray) == tray._icon_cache.checking().cacheKey()
    finally:
        tray._run_window = None


@pytest.mark.parametrize(
    ("preview_args", "accepted_args"),
    [(["--dry-run"], ()), (["--only", "flatpak", "--dry-run"], (["--only", "flatpak"],))],
)
def test_run_after_preview_preserves_scope(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
    preview_args: list[str],
    accepted_args: tuple[object, ...],
) -> None:
    updates: list[tuple[object, ...]] = []
    callbacks: list[Callable[[], None]] = []

    class FakeWindow:
        def shutdown(self) -> None: ...

        is_active = False
        monitor_status_changed = type("S", (), {"connect": lambda *_a: None})()
        closed = type("S", (), {"connect": lambda *_a: None})()

        def __init__(self, *_a: object, on_run_for_real: Callable[[], None], **_kw: object) -> None:
            callbacks.append(on_run_for_real)

        def show(self) -> None: ...

    monkeypatch.setattr("uptray.gui.tray.RunWindow", FakeWindow)
    monkeypatch.setattr(tray, "_run_topgrade", lambda *args: updates.append(args))

    tray._open_run_window(preview_args)
    callbacks[0]()

    assert updates == [accepted_args]


def test_quit_stops_running_window_before_quitting(
    tray: Tray,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class FakeWindow:
        def __init__(self, *, allow: bool = True) -> None:
            self.allow = allow

        def confirm_stop(self) -> bool:
            calls.append("ask")
            return self.allow

        def shutdown(self) -> None:
            calls.append("window")

    monkeypatch.setattr("uptray.gui.tray.QApplication.quit", lambda: calls.append("quit"))
    tray._run_window = FakeWindow()

    tray._quit()
    assert calls == ["ask", "window", "quit"]

    calls.clear()
    tray._run_window = FakeWindow(allow=False)
    tray._quit()
    assert calls == ["ask"]  # declined: the update keeps running, app stays up


def _patch_check_thread(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    started: list[int] = []

    class FakeThread:
        def __init__(self, *_a: object) -> None:
            self.finished = type("S", (), {"connect": lambda *_a: None})()

        def isRunning(self) -> bool:  # noqa: N802
            return False

        def start(self) -> None:
            started.append(1)

    monkeypatch.setattr("uptray.gui.tray.CheckThread", FakeThread)
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: True)
    return started


def test_forced_check_runs_while_snoozed(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> None:
    started = _patch_check_thread(tray, monkeypatch)
    tray._snooze(1)

    tray._start_check()
    assert started == []
    tray._start_check(force=True)
    assert started == [1]


def test_reboot_flag_stays_false_while_snoozed(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.send_message", lambda s, *a, **k: sent.append(s))
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    tray._snooze(1)
    reboot = CheckResult(
        source="reboot", updates=[Update("kernel", "", "reboot required", "reboot")]
    )

    tray._on_check_done([reboot])

    assert sent == []
    assert tray._state.reboot_notified is False


def test_default_left_click_shows_updates(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtWidgets import QSystemTrayIcon

    tray._cfg.tray.click_action = "default"
    shown: list[int] = []
    monkeypatch.setattr(tray, "_show_updates", lambda: shown.append(1))

    tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)

    assert shown == [1]


def test_show_updates_opens_dialog_on_errors(tray: Tray, monkeypatch: pytest.MonkeyPatch) -> None:
    """The dialog learns when the list was checked and how to recover from errors."""
    seen: list[object] = []

    def while_open(dialog: _FakeUpdatesDialog) -> None:
        seen.append((dialog.results, dialog.checked_at))
        dialog.callbacks["check"]()  # answered while the dialog is still open

    opened = _fake_updates_dialog(monkeypatch, while_open)
    fired: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: False)
    monkeypatch.setattr(tray, "_open_settings", lambda: fired.append("settings"))
    tray._results = [CheckResult(source="pacman", error="boom")]
    tray._last_check = datetime.now().astimezone() - timedelta(minutes=4)

    tray._show_updates()

    assert seen == [(tray._results, tray._last_check)]
    opened[0].callbacks["settings"]()
    assert fired == ["settings"]
    # Offline, the tray answers why nothing is running.
    assert opened[0].shown == [("checking", "offline")]


def test_open_updates_dialog_follows_each_check(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While the dialog is open, a finished check replaces what it shows."""
    fresh = [
        CheckResult(source="pacman", updates=[Update("linux", "6.12.8-1", "6.12.9-1", "pacman")])
    ]
    stale = [CheckResult(source="pacman")]
    checked = datetime.now().astimezone() - timedelta(hours=1)
    monkeypatch.setattr("uptray.gui.tray.send_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    seen: list[object] = []

    def while_open(dialog: _FakeUpdatesDialog) -> None:
        seen.append(tray._updates_dialog is dialog)
        tray._on_check_done(fresh)

    opened = _fake_updates_dialog(monkeypatch, while_open)
    tray._results = stale
    tray._last_check = checked

    tray._show_updates()
    dialog = opened[0]
    assert (dialog.results, dialog.checked_at) == (stale, checked)
    assert seen == [True]
    assert dialog.shown == [("results", fresh, tray._last_check)]

    # Closed: a later check does not reach it, and a click opens a fresh dialog.
    tray._on_check_done(stale)
    assert len(dialog.shown) == 1
    tray._show_updates()
    assert len(opened) == 2 and opened[1].results == stale


def test_view_updates_while_verifying_waits_for_the_fresh_check(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a run the old list no longer applies: the dialog waits instead of a balloon."""
    messages: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.send_message", lambda title, *_a: messages.append(title))
    opened = _fake_updates_dialog(monkeypatch)
    tray._verifying = True
    tray._last_check = datetime.now().astimezone() - timedelta(minutes=1)

    tray._show_updates()
    assert messages == []
    assert opened[0].shown == [("checking", None)]

    tray._offline = True
    tray._show_updates()
    assert opened[1].shown == [("checking", "offline")]


def test_an_open_updates_dialog_is_brought_forward_not_duplicated(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _fake_updates_dialog(monkeypatch, lambda dialog: tray._show_updates())

    tray._show_updates()

    assert len(opened) == 1
    assert opened[0].brought_forward == 1


def test_check_from_an_open_dialog_waits_for_a_running_update(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A result taken mid-update would be thrown away, so the dialog says so instead."""
    forced: list[None] = []
    monkeypatch.setattr(tray, "_force_check", lambda: forced.append(None))
    monkeypatch.setattr(tray, "_active_run", lambda: object())
    opened = _fake_updates_dialog(monkeypatch, lambda dialog: dialog.callbacks["check"]())

    tray._show_updates()

    assert opened[0].shown == [("checking", "update")]
    assert forced == []


def test_check_from_an_open_dialog_starts_a_check(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: True)
    monkeypatch.setattr("uptray.gui.tray.CheckThread", lambda _cfg: _NoopCheckThread())
    opened = _fake_updates_dialog(monkeypatch, lambda dialog: dialog.callbacks["check"]())

    tray._show_updates()

    assert opened[0].shown == [("checking", None)]


class _NoopCheckThread:
    """A check thread that never finishes: the dialog must stay on "Checking"."""

    def __init__(self) -> None:
        self.finished = _SignalStub()

    def start(self) -> None: ...

    def isRunning(self) -> bool:  # noqa: N802
        return False


class _SignalStub:
    def connect(self, _slot: object) -> None: ...


def test_check_maintenance_opens_the_dialog_even_when_clean(
    tray: Tray, monkeypatch: pytest.MonkeyPatch
) -> None:
    messages: list[str] = []
    monkeypatch.setattr("uptray.gui.tray.send_message", lambda s, *_a, **_k: messages.append(s))
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    opened: list[list[object]] = []

    class FakeMaintenanceDialog:
        def __init__(self, findings: list[object]) -> None:
            opened.append(findings)

        def exec(self) -> int:
            return 0

    monkeypatch.setattr("uptray.gui.tray.MaintenanceDialog", FakeMaintenanceDialog)
    before = tray._state.maintenance_check_date

    tray._check_maintenance()

    assert opened == [[]]
    assert messages == []
    assert tray._state.maintenance_check_date == before  # a clean result is not a reminder


def test_shutdown_waits_a_bounded_time_for_a_running_check(tray: Tray) -> None:
    waited: list[tuple[object, ...]] = []

    class RunningThread:
        def isRunning(self) -> bool:  # noqa: N802
            return True

        def wait(self, *timeout: object) -> bool:
            waited.append(timeout)
            return True

    tray._check_thread = RunningThread()  # type: ignore[assignment]

    tray.shutdown()

    # Destroying a running QThread aborts the process, but a stuck check must not hang quit.
    assert waited and waited[0] and 0 < waited[0][0] <= 30_000  # type: ignore[operator]


def test_preview_while_an_update_is_running_uses_a_tray_hint(tray: Tray) -> None:
    from PySide6.QtWidgets import QWidget

    window = QWidget()
    window.is_active = True  # type: ignore[attr-defined]
    window.is_dry_run = False  # type: ignore[attr-defined]
    shown: list[str] = []
    window.showNormal = lambda: shown.append("show")  # type: ignore[method-assign]
    window.raise_ = lambda: None  # type: ignore[method-assign]
    window.activateWindow = lambda: None  # type: ignore[method-assign]
    window.focus_pending_input = lambda: None  # type: ignore[method-assign]
    tray._run_window = window  # type: ignore[assignment]
    messages: list[tuple[object, ...]] = []
    tray.showMessage = lambda *args, **_kwargs: messages.append(args)  # type: ignore[method-assign]

    tray._preview_topgrade()

    assert shown == ["show"]
    assert "An update is already running, so this preview was not started." in str(messages[0])

    messages.clear()
    shown.clear()
    window.is_dry_run = True  # type: ignore[attr-defined]
    tray._preview_topgrade()

    assert shown == ["show"]
    assert messages == []

    tray._run_topgrade()

    assert "A preview is already running, so this update was not started." in str(messages[-1])
    tray._run_window = None


def test_snooze_until_tomorrow_ends_at_local_midnight(tray: Tray) -> None:
    from uptray.gui.tray_logic import next_local_midnight

    tray._snooze_until_tomorrow()

    assert tray._snooze_until == next_local_midnight()
    assert tray._action_status.text().startswith("Snoozed until ")
    assert tray._snooze_until.strftime("%Y-%m-%d") in tray._action_status.text()


def test_run_tray_reports_a_lock_error(monkeypatch, capsys) -> None:  # noqa: ANN001
    from uptray.gui.tray import run_tray

    def boom() -> None:
        raise PermissionError("denied")

    monkeypatch.setattr("uptray.gui.tray._acquire_instance_lock", boom)

    assert run_tray(Config()) == 2
    assert "could not create the tray lock" in capsys.readouterr().err


@pytest.mark.parametrize("signum", ["SIGTERM", "SIGHUP"])
def test_quit_signals_quit_the_event_loop(signum: str) -> None:
    import os
    import subprocess
    import sys

    script = f"""
import os
import signal
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from uptray.gui.tray import install_termination_handler

app = QApplication([])
install_termination_handler(app)
QTimer.singleShot(200, lambda: os.kill(os.getpid(), signal.{signum}))
QTimer.singleShot(5000, lambda: os._exit(2))
raise SystemExit(app.exec())
"""
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        check=False,
        timeout=15,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("offline", [False, True])
def test_run_completion_supersedes_queued_check_results(
    tray: Tray, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, offline: bool
) -> None:
    from threading import Event

    online = True
    scans: list[CheckThread] = []
    notifications: list[object] = []
    pending_update = Update("old", "1", "2", "pacman")
    stale_results = [CheckResult("pacman", [pending_update, pending_update])]
    fresh_results = [CheckResult("pacman", error="mirror failed" if offline else None)]
    release_stale = Event()

    def check(worker: CheckThread) -> None:
        scans.append(worker)
        if len(scans) == 1:
            release_stale.wait(timeout=2)
            worker.results = stale_results
        else:
            worker.results = fresh_results

    monkeypatch.setattr("uptray.gui.tray.is_online", lambda: online)
    monkeypatch.setattr(
        "uptray.gui.tray.send_notification", lambda r, **_kw: notifications.append(r)
    )
    monkeypatch.setattr("uptray.gui.tray.maintenance_summary", lambda: [])
    monkeypatch.setattr(CheckThread, "run", check)
    tray._on_check_done([CheckResult("pacman", [pending_update])])
    notifications.clear()
    tray._start_check()
    stale = tray._check_thread
    assert stale is not None

    try:
        # Cover both signal-orderings without delivering the queued finished callback yet.
        if offline:
            release_stale.set()
            assert stale.wait(1000)
            online = False
        tray._on_run_finished(0)
        assert tray._check_thread is stale
        assert tray._action_status.text() == "Verifying updates…"
        assert "Verifying updates" in tray.toolTip()
        assert "available" not in tray.toolTip()
        assert "pacman (1)" not in [action.text() for action in tray.contextMenu().actions()]
        assert tray.icon().cacheKey() == tray._icon_cache.checking().cacheKey()
    finally:
        release_stale.set()

    if offline:
        qtbot.waitUntil(tray._offline_retry.isActive)
        assert tray._action_status.text() == "Verifying updates — waiting for network"
        assert len(scans) == 1
        assert notifications == []
        online = True
        tray._offline_retry.timeout.emit()

    qtbot.waitUntil(lambda: tray._results == fresh_results)
    assert len(scans) == 2
    assert notifications == []
    assert "Verifying updates" not in tray.toolTip()
    if offline:
        assert "Update check failed" in tray.toolTip()
        assert tray.icon().cacheKey() == tray._icon_cache.error().cacheKey()
    else:
        assert "System is up to date" in tray.toolTip()
        assert tray.icon().cacheKey() == tray._icon_cache.uptodate().cacheKey()
