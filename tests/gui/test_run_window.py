"""Tests for the in-app topgrade run window."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

from uptray.core.models import Config  # noqa: E402
from uptray.gui.run_window import RunWindow  # noqa: E402
from uptray.gui.style import colors  # noqa: E402


def _command(tmp_path: Path, body: str, *, name: str = "fixture.sh") -> list[str]:
    script = tmp_path / name
    script.write_text(body, encoding="utf-8")
    return ["/bin/sh", str(script)]


def _fake_command(tmp_path: Path, *, fail: bool = False) -> list[str]:
    script = tmp_path / ("fail.sh" if fail else "ok.sh")
    if fail:
        script.write_text(
            "#!/bin/sh\n"
            "printf '\\n── 12:00:00 - Broken ──────────\\n'\n"
            "printf 'Broken: FAILED: disk full\\n'\n"
            "exit 2\n",
            encoding="utf-8",
        )
    else:
        script.write_text(
            "#!/bin/sh\n"
            "printf '\\n── 12:00:00 - Demo ──────────\\n'\n"
            "printf 'Demo: OK\\n'\n"
            "exit 0\n",
            encoding="utf-8",
        )
    script.chmod(0o755)
    return ["/bin/sh", str(script)]


def test_run_window_mode_toggle_switches_stack(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
    )
    assert window._stack.currentIndex() == 0
    window._set_mode("verbose")
    assert window._stack.currentIndex() == 1
    assert window._mode_verbose.isChecked()
    window.close()


def test_failed_run_makes_try_again_the_default_and_offers_diagnose(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path, fail=True),
    )
    assert window._btn_diagnose.isHidden()  # nothing has failed yet
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert window._returncode not in (None, 0)
    assert window._btn_try_again.isDefault()
    assert not window._btn_diagnose.isDefault()
    assert not window._btn_diagnose.isHidden()
    window._toggle_diagnose()
    assert not window._diagnose.isHidden()
    window.close()


def test_successful_and_cancelled_runs_do_not_offer_diagnose(
    qapp, qtbot, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = RunWindow(
        Config(run_mode="simple"),
        command=_slow_command(tmp_path),
        runs_dir=tmp_path / "runs",
    )
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)
    window.show()
    assert window._btn_diagnose.isHidden()
    qtbot.waitUntil(lambda: window._current_step == "Slow", timeout=5000)
    window._cancel()
    assert window.windowTitle() == "Stopping the update — Uptray"
    qtbot.waitUntil(lambda: window._returncode is not None)
    assert window.windowTitle() == "Update cancelled — Uptray"
    assert window._btn_diagnose.isHidden()
    window.shutdown()

    done = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    qtbot.waitUntil(lambda: done._returncode is not None, timeout=5000)
    assert done._returncode == 0
    assert done._btn_diagnose.isHidden()
    assert done._btn_close.isDefault()
    done.close()


def test_open_diagnose_drawer_keeps_its_toggle_until_closed(
    qapp, qtbot, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path, fail=True),
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    window._toggle_diagnose()
    assert not window._diagnose.isHidden()
    # Retrying replaces the failure, but the open drawer must stay closable.
    monkeypatch.setattr(window, "_start", lambda: None)
    window._try_again()

    assert not window._btn_diagnose.isHidden()
    window._toggle_diagnose()
    assert window._diagnose.isHidden()
    assert window._btn_diagnose.isHidden()
    window.shutdown()


def test_diagnose_drawer_says_what_leaves_the_machine(qapp, tmp_path) -> None:  # noqa: ANN001
    from PySide6.QtWidgets import QLabel

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    text = " ".join(label.text() for label in window._diagnose.findChildren(QLabel))

    assert "sends what it reads to its provider" in text
    window.close()


def test_review_log_lists_current_transcript(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    runs = tmp_path / "runs"
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
        runs_dir=runs,
    )
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert window._log_path is not None
    assert window._log_path.is_file()
    assert window._log_path.parent == runs
    from uptray.gui.run_window import ReviewLogDialog

    dialog = ReviewLogDialog(current=window._log_path, runs_dir=runs)
    assert dialog._list.count() >= 1
    dialog.close()
    window.close()


def test_run_window_prompt_bar_announces_and_clears(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    """Detected [Y/n] prompts show the strip; cleared events hide it."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    from uptray.core.topgrade_session import PromptCleared, PromptRequest

    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
    )
    window._on_session_event(PromptRequest(question="Continue? [y/N]:"))
    assert not window._prompt_bar.isHidden()
    assert "Continue?" in window._prompt_label.text()
    window._on_session_event(PromptCleared())
    assert window._prompt_bar.isHidden()
    window.close()


def test_diagnose_drawer_opens_resizable(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    """The diagnose drawer takes a substantial, user-resizable share."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    window._toggle_diagnose()
    assert not window._diagnose.isHidden()
    sizes = window._splitter.sizes()
    assert sizes[1] >= 200
    window._toggle_diagnose()
    assert window._diagnose.isHidden()
    window.close()


def _slow_command(tmp_path: Path) -> list[str]:
    script = tmp_path / "slow.sh"
    script.write_text(
        "#!/bin/sh\nprintf '\\n── 12:00:00 - Slow ──────────\\n'\nsleep 30\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return ["/bin/sh", str(script)]


def _running_window(qtbot, tmp_path: Path) -> RunWindow:  # noqa: ANN001
    window = RunWindow(
        Config(run_mode="simple"),
        command=_slow_command(tmp_path),
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._current_step == "Slow", timeout=5000)
    return window


def test_close_while_running_hides_and_keeps_running(
    qapp,
    qtbot,
    tmp_path,
    sent_messages,  # noqa: ANN001
) -> None:
    window = _running_window(qtbot, tmp_path)

    window.close()
    window.close()

    assert window.isHidden()
    assert window.is_active
    assert sent_messages == [
        (
            "Still running in the background",
            "Choose Open current run in the tray to bring the window back.",
        ),
    ]
    window.shutdown()
    assert not window.is_active


def test_cancel_declined_keeps_update_running(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = _running_window(qtbot, tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.No)

    window._cancel()

    assert window.is_active
    window.shutdown()


def test_confirmed_cancel_is_not_reported_as_a_failure(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,
    sent_messages,  # noqa: ANN001
) -> None:
    from PySide6.QtWidgets import QMessageBox

    window = _running_window(qtbot, tmp_path)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a, **_k: QMessageBox.StandardButton.Yes)

    window._cancel()
    qtbot.waitUntil(lambda: window.monitor_status == "Update cancelled", timeout=5000)
    assert "Update failed" not in [summary for summary, _body in sent_messages]


def test_escape_hides_a_running_window_and_closes_a_finished_one(
    qapp, qtbot, tmp_path, sent_messages  # noqa: ANN001
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    running = _running_window(qtbot, tmp_path)
    QTest.keyClick(running, Qt.Key.Key_Escape)
    assert running.isHidden()  # the same as the ✕: out of sight, the update goes on
    assert running.is_active
    still_running = (
        "Still running in the background",
        "Choose Open current run in the tray to bring the window back.",
    )
    assert still_running in sent_messages
    running.shutdown()

    done = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    done.show()
    qtbot.waitUntil(lambda: done._returncode is not None, timeout=5000)
    QTest.keyClick(done, Qt.Key.Key_Escape)
    assert not done.isVisible()


def test_escape_stays_with_a_pending_question(
    qapp, qtbot, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    """A question waiting for an answer keeps the window; Esc must not hide it."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from uptray.core.topgrade_session import PromptRequest

    window = _running_window(qtbot, tmp_path)
    monkeypatch.setattr(window, "confirm_stop", lambda: False)
    window._on_session_event(
        PromptRequest(question="Replace firefox with the newer version? [Y/n] ")
    )

    QTest.keyClick(window, Qt.Key.Key_Escape)

    assert not window.isHidden()
    window.shutdown()


def _footer_buttons(window: RunWindow) -> list:  # noqa: ANN201
    """The footer's visible buttons from left to right."""
    from PySide6.QtCore import QPoint

    buttons = [
        button
        for button in (
            window._btn_cancel,
            window._btn_try_again,
            window._btn_run_real,
            window._btn_hide,
            window._btn_close,
        )
        if not button.isHidden()
    ]
    return sorted(buttons, key=lambda button: button.mapTo(window, QPoint(0, 0)).x())


def test_footer_keeps_its_slots(qapp, qtbot, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """Stop keeps the left and Close the right; only what they may do changes."""
    from PySide6.QtCore import QPoint

    window = _running_window(qtbot, tmp_path)
    running = _footer_buttons(window)
    assert [button.text() for button in running] == ["Stop update", "Hide to tray", "Close"]
    assert running[0] is window._btn_cancel
    assert running[-1] is window._btn_close
    assert not window._btn_close.isEnabled()  # a running update can only be hidden
    close_x = running[-1].mapTo(window, QPoint(0, 0)).x()

    monkeypatch.setattr(window, "confirm_stop", lambda: True)
    window._cancel()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    stopped = _footer_buttons(window)
    assert [button.text() for button in stopped] == ["Try again", "Close"]
    assert stopped[-1] is window._btn_close
    assert window._btn_close.isEnabled()
    assert stopped[-1].mapTo(window, QPoint(0, 0)).x() == close_x
    window.close()


def test_stopping_a_preview_asks_nothing(qapp, qtbot, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """A preview changes nothing on the system, so stopping it is not confirmed."""
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []

    def refuse(*args: object, **_kwargs: object) -> QMessageBox.StandardButton:
        asked.append(str(args[1]))
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", refuse)
    window = RunWindow(
        Config(run_mode="simple"),
        command=_slow_command(tmp_path),
        extra_args=["--dry-run"],
        on_run_for_real=lambda: None,
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._current_step == "Slow", timeout=5000)
    assert window._btn_cancel.text() == "Stop preview"

    window._btn_cancel.click()

    assert asked == []
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert window.monitor_status == "Preview cancelled"
    window.close()


def test_hidden_window_notifies_once_on_finish(
    qapp,
    qtbot,
    tmp_path,
    sent_messages,  # noqa: ANN001
) -> None:
    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )

    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    assert [summary for summary, _ in sent_messages] == ["Update finished"]
    window.close()


def test_askpass_is_waiting_with_a_masked_focused_input(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    from uptray.core.topgrade_session import AskpassRequest

    window = _running_window(qtbot, tmp_path)
    assert window._session is not None
    replies: list[tuple[int, str | None]] = []
    monkeypatch.setattr(
        window._session,
        "reply_askpass",
        lambda request_id, password: replies.append(
            (request_id, password),
        ),
    )
    window._handle_askpass(AskpassRequest(prompt="[sudo] password", request_id=1))
    window._tick()
    assert window._state_label.text() == "Waiting for a password"
    assert window.monitor_status == "Waiting for a password · Slow"
    assert window._prompt_detail.text() == "[sudo] password"
    assert not window._prompt_bar.isHidden()
    assert window._btn_prompt_yes.isHidden()
    assert window._prompt_input.echoMode() == QLineEdit.EchoMode.Password
    assert window.focusWidget() is window._prompt_input
    QTest.keyClicks(window._prompt_input, "fixture-password")
    QTest.keyClick(window._prompt_input, Qt.Key.Key_Return)
    assert replies == [(1, "fixture-password")]
    assert window._prompt_input.text() == ""
    assert window._prompt_bar.isHidden()
    assert window.monitor_status == "Updating · Slow"
    window.shutdown()


def test_askpass_expiry_preserves_other_input_and_reveals_live_decisions(
    qapp,
    qtbot,
    tmp_path,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import AskpassExpired, AskpassRequest, RetryPrompt

    window = _running_window(qtbot, tmp_path)
    window._on_session_event(AskpassRequest("First password", 1))
    window._on_session_event(AskpassRequest("Queued password", 2))
    window._on_session_event(AskpassRequest("Next password", 3))
    window._on_session_event(RetryPrompt("Slow"))
    window._prompt_input.setText("first answer")

    window._on_session_event(AskpassExpired(2))
    assert window._prompt_detail.text() == "First password"
    assert window._prompt_input.text() == "first answer"

    window._on_session_event(AskpassExpired(1))
    assert window._prompt_detail.text() == "Next password"
    assert window._prompt_input.text() == ""
    assert window.focusWidget() is window._prompt_input

    window._prompt_input.setText("next answer")
    window._on_session_event(AskpassExpired(1))
    assert window._prompt_input.text() == "next answer"

    window._on_session_event(AskpassExpired(3))
    assert window._prompt_input.text() == ""
    assert window._prompt_label.text() == "Retry the Slow step?"
    assert window.focusWidget() is window._btn_retry
    assert window.monitor_status == "Waiting for your answer · Slow"
    window.shutdown()


def test_run_window_remembers_geometry_and_body_split(qapp, tmp_path) -> None:  # noqa: ANN001
    def make() -> RunWindow:
        return RunWindow(
            Config(run_mode="simple"),
            command=_fake_command(tmp_path),
            runs_dir=tmp_path / "runs",
        )

    first = make()
    first.resize(1100, 760)  # well above the 840x560 minimum
    first.show()
    qapp.processEvents()
    first._body.setSizes([300, 500])
    qapp.processEvents()
    saved = first._body.sizes()[0]
    saved_size = (first.width(), first.height())  # what the (small) screen allowed
    first.shutdown()

    # Compare laid-out windows: an unshown splitter's sizes depend on font metrics.
    second = make()
    second.show()
    qapp.processEvents()
    assert (second.width(), second.height()) == saved_size
    assert abs(second._body.sizes()[0] - saved) < 10
    second.shutdown()


def test_failed_run_shows_topgrade_reason(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path, fail=True),
        runs_dir=tmp_path / "runs",
    )
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    assert "disk full" in window._subtitle_label.text()
    assert "disk full" in window._diagnose_prompt()
    window.close()


def test_dry_run_offers_run_for_real(qapp, qtbot, tmp_path, sent_messages) -> None:  # noqa: ANN001
    calls: list[str] = []
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
        extra_args=["--run-type=dry", "--only", "flatpak"],
        on_run_for_real=lambda: calls.append("real"),
        runs_dir=tmp_path / "runs",
    )
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    assert window._state_label.text() == "Preview complete"
    assert sent_messages == [("Preview finished", "No changes were made.\nPreview Flatpak")]
    assert not window._btn_run_real.isHidden()
    window._btn_run_real.click()
    assert calls == ["real"]
    window.close()


def test_silent_step_gets_no_output_hint(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    window = _running_window(qtbot, tmp_path)
    qtbot.waitUntil(lambda: window._current_step == "Slow", timeout=5000)

    window._last_output -= 200
    window._refresh_subtitle()

    assert "no new output for 3:20" in window._subtitle_label.text()
    assert "left" not in window._subtitle_label.text()
    assert "left" not in window.monitor_status
    window.shutdown()


def test_typed_prompt_answer_is_sent_to_terminal(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import PromptRequest

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    written: list[str] = []
    window._pty_write = written.append  # type: ignore[method-assign]

    question = "Packages to exclude (eg: 1 2 3, 1-3 or ^4) ==> "
    window._on_session_event(PromptRequest(question=question, free_text=True))
    assert not window._prompt_input.isHidden()
    assert window._btn_prompt_yes.isHidden()
    assert not window._prompt_key_buttons  # no keys advertised, so nothing to click
    window._prompt_input.setText("s")
    window._send_prompt_text()

    assert written == ["s\n"]
    assert window._prompt_bar.isHidden()
    window.close()


def test_prompt_brings_back_a_hidden_window(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """It comes back without taking the keyboard, which the window manager may refuse anyway."""
    from PySide6.QtCore import Qt

    from uptray.core.topgrade_session import PromptRequest

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    grabs: list[str] = []
    monkeypatch.setattr(window, "activateWindow", lambda: grabs.append("activate"))
    monkeypatch.setattr(window, "raise_", lambda: grabs.append("raise"))
    assert window.isHidden()

    window._on_session_event(PromptRequest(question="Continue? [y/N]:"))

    assert window.isVisible()
    assert grabs == []
    assert not window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert window.focusWidget() is window._btn_prompt_no  # ready for when it is activated
    window.shutdown()


def test_an_open_page_viewer_gets_a_bar_that_says_how_to_continue(qapp, tmp_path) -> None:  # noqa: ANN001
    """A viewer prints nothing while it waits, so the window used to look stuck."""
    from uptray.core.topgrade_session import PagerOpened, StepEvent

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    assert window.isHidden()
    window._apply_step(StepEvent("System update", "running", latest_line="downloading"))

    window._on_session_event(PagerOpened(program="less"))

    assert window.isVisible()
    assert window._prompt_bar.isVisible()
    assert window._prompt_label.text() == "A page viewer (less) is open in the terminal"
    assert window._prompt_detail.text() == (
        "The update continues once it is closed. Open the terminal to read it, or close it now."
    )
    assert window._btn_pager_read.isVisible()
    assert window._btn_pager_close.isVisible()
    assert window._btn_prompt_yes.isHidden()
    assert window._btn_prompt_no.isHidden()
    assert window._btn_prompt_term.isHidden()
    assert window._prompt_input.isHidden()
    assert window._state_label.text() == "Waiting for you"
    assert window._subtitle_label.text() == "Step · System update"
    assert window.windowTitle() == "Waiting for you — Uptray"
    assert window.monitor_status == "Waiting for you · System update"
    assert "Waiting for you" in window._step_items["System update"].text()
    assert window._progress.isHidden()  # nothing moves while the reader reads
    window.shutdown()


def test_read_in_terminal_shows_the_document_and_keeps_the_bar(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    from PySide6.QtCore import Qt

    from uptray.core.topgrade_session import PagerOpened

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    window._on_session_event(PagerOpened(program="less"))

    qtbot.mouseClick(window._btn_pager_read, Qt.MouseButton.LeftButton)

    assert window._stack.currentIndex() == 1  # the terminal, where the document is
    assert window._btn_pager_read.isHidden()
    assert window._btn_pager_close.isVisible()
    assert window._prompt_detail.text() == (
        "The update continues once it is closed. Scroll with Enter or Space; press q to close it."
    )
    assert window._state_label.text() == "Waiting for you"
    window.shutdown()


def test_close_and_continue_sends_q_once_and_the_bar_waits_for_the_viewer_to_go(
    qapp, tmp_path, monkeypatch
) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import PagerClosed, PagerOpened, StepEvent

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    window._apply_step(StepEvent("System update", "running", latest_line="downloading"))
    written: list[str] = []
    monkeypatch.setattr(window, "_pty_write", written.append)
    window._on_session_event(PagerOpened(program="less"))

    window._btn_pager_close.click()
    window._btn_pager_close.click()  # a second q would reach the command behind the viewer

    assert written == ["q"]
    assert not window._btn_pager_close.isEnabled()
    assert window._prompt_bar.isVisible()  # the session has not said the viewer is gone

    window._on_session_event(PagerClosed())

    assert window._prompt_bar.isHidden()
    assert window._state_label.text() == "System update"
    assert window._subtitle_label.text() == "Step 1 · In progress"
    assert window._progress.isVisible()
    assert window.windowTitle() == "Updating your computer — Uptray"
    window.shutdown()


def test_a_password_outranks_an_open_page_viewer(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import AskpassExpired, AskpassRequest, PagerOpened

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    window._on_session_event(PagerOpened(program="less"))
    window._on_session_event(AskpassRequest(prompt="[sudo] password for me: ", request_id=1))

    assert window._prompt_label.text() == "Password required"
    assert window._prompt_input.isVisible()
    assert window._btn_pager_close.isHidden()

    window._on_session_event(AskpassExpired(request_id=1))

    assert window._prompt_label.text() == "A page viewer (less) is open in the terminal"
    assert window._btn_pager_close.isVisible()
    window.shutdown()


def test_a_page_viewer_brings_back_a_hidden_window_and_says_so_once(
    qapp, tmp_path, sent_messages  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import PagerClosed, PagerOpened

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    assert window.isHidden()

    window._on_session_event(PagerOpened(program="less"))
    window._on_session_event(PagerOpened(program="more"))  # another viewer, the same wait

    assert window.isVisible()
    assert [summary for summary, _ in sent_messages] == ["Topgrade is waiting for you"]
    assert sent_messages[0][1] == (
        "A page viewer (less) is open in the terminal. The update continues once it is closed."
    )

    window._on_session_event(PagerClosed())
    window._on_session_event(PagerOpened(program="less"))  # a new document to read

    assert [summary for summary, _ in sent_messages] == ["Topgrade is waiting for you"] * 2
    window.shutdown()


def test_a_settings_file_topgrade_could_not_read_is_warned_about(qapp, tmp_path) -> None:  # noqa: ANN001
    """Topgrade only prints this and then runs on defaults; the window keeps it in view."""
    from uptray.core.topgrade_session import SettingsIgnored

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    window._on_session_event(SettingsIgnored(
        path="/home/me/.config/topgrade.toml", reason="TOML parse error at line 16, column 1"
    ))

    assert not window._warning_label.isHidden()
    assert "Topgrade could not read its settings file" in window._warning_label.text()
    assert "running with its default settings" in window._warning_label.text()
    assert "Fix the file, then try again." in window._warning_label.text()
    assert "/home/me/.config/topgrade.toml" in window._warning_label.toolTip()
    assert "line 16" in window._warning_label.toolTip()
    window.shutdown()


def test_window_closed_before_start_never_launches(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )

    window.close()
    qtbot.wait(50)

    assert window._session is None


def test_operation_progress_resets_between_steps(qapp, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import SessionFinished, StepEvent

    window = RunWindow(Config(), command=_fake_command(tmp_path))
    updates: list[float | None] = []
    monkeypatch.setattr(window._task_progress, "update", updates.append)
    window._apply_step(StepEvent("System update", "running", latest_line="integrity 43%"))
    assert window._progress.maximum() == 0  # one sample is not yet a trend
    assert updates[-1] is None
    window._apply_step(StepEvent("System update", "running", latest_line="integrity 61%"))
    assert window._progress.maximum() == 100
    assert window._progress.value() == 61
    assert updates[-1] == 0.61
    window._apply_step(StepEvent("Flatpak", "running", latest_line="Starting…"))
    assert window._progress.maximum() == 0
    assert updates[-1] is None
    window._finish(SessionFinished(returncode=0, log_path=tmp_path / "run.log"))
    assert updates[-1] is None
    window.close()


def test_carriage_return_stream_updates_both_progress_indicators(
    qapp,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import _ParserState, parse_topgrade_chunk

    window = RunWindow(Config(), command=_fake_command(tmp_path))
    updates: list[float | None] = []
    monkeypatch.setattr(window._task_progress, "update", updates.append)
    state = _ParserState()
    for event in parse_topgrade_chunk(state, "── System update ──\n"):
        window._on_session_event(event)
    for percent in (10, 50, 80, 100):
        for event in parse_topgrade_chunk(state, f"\rchecking integrity {percent}%"):
            window._on_session_event(event)
        if percent in (10, 100):
            # The first sample and a finished operation are not progress.
            assert window._progress.maximum() == 0
            assert updates[-1] is None
        else:
            assert window._progress.value() == percent
            assert updates[-1] == percent / 100
    window.close()


def test_progress_ignores_finished_files_and_stray_figures(
    qapp, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    """One "100%" per downloaded file must not read as a finished update."""
    from uptray.core.topgrade_session import StepEvent

    window = RunWindow(Config(), command=_fake_command(tmp_path))
    updates: list[float | None] = []
    monkeypatch.setattr(window._task_progress, "update", updates.append)

    def feed(line: str, expected: int | None) -> None:
        window._apply_step(StepEvent("System update", "running", latest_line=line))
        if expected is None:
            assert window._progress.maximum() == 0  # busy
            assert updates[-1] is None
        else:
            assert window._progress.value() == expected
            assert updates[-1] == expected / 100

    # pacman's repo sync ends every line with 100%.
    feed("core   156.2 KiB   284 KiB/s 00:01 [######################] 100%", None)
    feed("extra 1846.9 KiB   12.3 MiB/s 00:01 [######################] 100%", None)
    feed("Packages (14) Upgrade, (2) New", None)
    # A real indicator climbs; a drop means the next file started over.
    feed("linux 134.2 MiB  12.30 MiB/s 00:11 [##################-----]  73%", None)
    feed("linux 176.9 MiB  12.30 MiB/s 00:06 [###########################]  91%", 91)
    feed("mesa   3.1 MiB  12.30 MiB/s 00:01 [####----------------------]  17%", None)
    feed("mesa   4.9 MiB  12.30 MiB/s 00:01 [########------------------]  31%", 31)
    # A figure inside a sentence is not a progress indicator.
    feed("build is using 88% of its disk quota", None)
    window.close()


def test_hidden_retry_restores_window_and_keyboard_answers_original_child(
    qapp,
    qtbot,
    tmp_path,
    sent_messages,  # noqa: ANN001
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from uptray.core.topgrade_session import RETRY_PROMPT, RetryPrompt

    command = _command(
        tmp_path,
        "printf '── Flatpak ──\n'\n"
        'while [ ! -f "$1" ]; do sleep 0.02; done\n'
        "stty raw -echo\n"
        "printf 'Flatpak: FAILED: Could not reach the remote repository.\\r\\n'\n"
        f"printf '{RETRY_PROMPT}'\n"
        "key=$(dd bs=1 count=1 2>/dev/null)\n"
        '[ "$key" = y ]\n',
    )
    trigger = tmp_path / "trigger"
    window = RunWindow(Config(), command=[*command, str(trigger)], runs_dir=tmp_path / "runs")
    window.show()
    qtbot.waitUntil(lambda: window._current_step == "Flatpak")
    original = window._session

    window.close()
    assert window.isHidden()
    trigger.touch()
    qtbot.waitUntil(lambda: window._state_label.text() == "Waiting for your answer")
    window._on_session_event(RetryPrompt("Flatpak"))
    window._tick()
    assert window.isVisible()
    assert window.monitor_status == "Waiting for your answer · Flatpak"
    assert window.windowTitle() == "Waiting for your answer — Uptray"
    assert window._prompt_label.text() == "Retry the Flatpak step?"
    assert "remote repository" in window._prompt_detail.text()
    assert window.focusWidget() is window._btn_retry
    assert [summary for summary, _ in sent_messages].count("Topgrade needs your answer") == 1

    QTest.keyClick(window._btn_retry, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: window._returncode is not None)
    assert window._returncode == 0
    assert window._session is original
    assert window._prompt_bar.isHidden()
    assert window._state_label.text() == "Update complete"
    window.close()


def test_verbose_single_key_clears_retry_with_no_extra_input(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import RetryPrompt

    window = _running_window(qtbot, tmp_path)
    assert window._session is not None
    written: list[str] = []
    monkeypatch.setattr(window._session, "write", written.append)
    window._on_session_event(RetryPrompt("Slow"))
    window._set_mode("verbose")
    window._term.input_ready.emit("n")
    assert window._stack.currentIndex() == 1
    assert written == ["n"]
    assert window._prompt_bar.isHidden()
    assert window.monitor_status == "Updating · Slow"
    window.shutdown()


@pytest.mark.parametrize("size", [(640, 480), (840, 560)])
def test_simple_monitor_keeps_wrapped_activity_and_prompt_available(
    qapp,
    qtbot,
    tmp_path,
    size,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import PromptRequest, StepEvent

    window = _running_window(qtbot, tmp_path)
    window.resize(*size)
    line = "Checking package " + "very-long-package-name-" * 20 + "see the end"
    window._on_session_event(StepEvent("Slow", "running", latest_line=line))
    window._on_session_event(PromptRequest("Proceed with the installation? [Y/n]"))
    qapp.processEvents()

    assert (window.width(), window.height()) == size
    assert window._steps_panel.isHidden() == (size[0] == 640)
    assert window._prompt_bar.isVisible()
    assert window._elapsed_label.isVisible()
    assert window._activity.isVisible()
    assert "see the end" in window._activity.toPlainText()
    block = window._activity.document().firstBlock()
    while "see the end" not in block.text():
        block = block.next()
    assert block.layout().lineCount() > 1
    assert window._activity.horizontalScrollBar().maximum() == 0
    assert window._btn_prompt_yes is window.focusWidget()
    window.shutdown()


def test_the_activity_ring_takes_its_room_from_the_margin_not_the_text(
    qapp, qtbot, tmp_path
) -> None:
    """The focus ring cost the activity text 4px of width. It is drawn in the
    page's margin now: the text column is the page between its 16px margins, as
    wide as it was before the ring, and it still lines up under the heading."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QTextBlock, QTextDocument
    from PySide6.QtWidgets import QLabel, QPlainTextEdit

    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    window.resize(1000, 700)
    qapp.processEvents()
    long_line = " ".join(f"package-name-{number:02d}" for number in range(40))
    window._on_session_event(StepEvent("Slow", "running", latest_line=long_line))
    qapp.processEvents()

    activity = window._activity
    page = activity.parentWidget()
    margin = round(activity.document().documentMargin())
    block = activity.document().find("package-name-00").block()
    # The same line in a plain document as wide as the page between its margins.
    reference = QTextDocument()
    reference.setDefaultFont(activity.font())
    option = reference.defaultTextOption()
    option.setWrapMode(activity.wordWrapMode())
    reference.setDefaultTextOption(option)
    reference.setPlainText(block.text())
    reference.setTextWidth(page.contentsRect().width() - 32 - 2 * margin)
    reference.documentLayout().documentSize()  # a plain document lays out on demand

    def lines(laid_out: QTextBlock) -> list[tuple[int, float]]:
        layout = laid_out.layout()
        return [
            (layout.lineAt(i).textStart(), layout.lineAt(i).naturalTextWidth())
            for i in range(layout.lineCount())
        ]

    def text_left(view: QPlainTextEdit) -> int:
        viewport = view.viewport().mapTo(page, QPoint(0, 0)).x()
        return viewport + margin

    heading = page.findChild(QLabel)
    assert heading is not None
    wrapped = lines(block)
    assert len(wrapped) > 3
    assert wrapped == lines(reference.firstBlock())
    assert activity.viewport().width() - 2 * margin == reference.textWidth()
    assert text_left(activity) - (heading.x() + heading.contentsMargins().left()) == margin
    window.shutdown()


def test_activity_reads_oldest_first_and_follows_the_newest_line(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """The feed read newest first while the Verbose terminal reads oldest first."""
    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        window._on_session_event(StepEvent("Slow", "running", latest_line="first thing"))
        window._on_session_event(StepEvent("Slow", "running", latest_line="second thing"))
        window._on_session_event(StepEvent("Slow", "running", latest_line="third thing"))
        text = window._activity.toPlainText()
        assert text.index("first thing") < text.index("second thing") < text.index("third thing")

        bar = window._activity.verticalScrollBar()
        assert bar.value() == bar.maximum()  # carried along to the newest line

        bar.setValue(0)  # the reader went back to look at something
        window._on_session_event(StepEvent("Slow", "running", latest_line="fourth thing"))
        assert bar.value() == 0  # and is left where they are
    finally:
        window.shutdown()


def test_activity_drops_lines_that_only_show_progress(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """"43%" and a bar of hashes are a redraw, not news."""
    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        for noise in ("43%", "[############] 100%", "────────", "⠋⠙⠹", "-", ""):
            window._on_session_event(StepEvent("Slow", "running", latest_line=noise))
        assert [line for _, _, line in window._activity_lines] == ["Started Slow"]

        window._on_session_event(
            StepEvent("Slow", "running", latest_line="Downloading firefox 45%")
        )
        assert "Downloading firefox 45%" in window._activity.toPlainText()
    finally:
        window.shutdown()


def test_a_progress_line_replaces_itself_and_columns_get_a_monospace_font(
    qapp, qtbot, tmp_path
) -> None:  # noqa: ANN001
    """Per-file download lines moved the feed along; a package table lost its columns."""
    from PySide6.QtGui import QFontDatabase, QTextDocument

    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        first = "Downloading firefox   45%   12.3 MiB/s   00:12"
        window._on_session_event(StepEvent("Slow", "running", latest_line=first))
        second = "Downloading firefox   80%   9.8 MiB/s   00:03"
        window._on_session_event(StepEvent("Slow", "running", latest_line=second))
        text = window._activity.toPlainText()
        assert text.count("Downloading firefox") == 1 and "80%" in text  # one line, moved on

        table = "org.videolan.VLC   stable   u   r   3.0.20   3.0.21   <   1.2 MB"
        window._on_session_event(StepEvent("Slow", "running", latest_line=table))
        assert "Downloading firefox" in window._activity.toPlainText()  # a table row stays too
        document: QTextDocument = window._activity.document()
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
        assert document.find(table).charFormat().fontFamilies() == [fixed]
        assert document.find("Started Slow").charFormat().fontFamilies() != [fixed]
    finally:
        window.shutdown()


@pytest.mark.parametrize(
    ("question", "default"),
    [
        ("Proceed with installation? [Y/n]", "yes"),
        ("Remove old packages? [y/N]", "no"),
        ("Continue? [y/n]", "no"),
    ],
)
def test_yes_no_prompt_focuses_the_answer_enter_would_give(
    qapp,
    qtbot,
    tmp_path,
    question: str,
    default: str,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import PromptRequest

    window = _running_window(qtbot, tmp_path)
    window._on_session_event(PromptRequest(question=question))

    expected = window._btn_prompt_yes if default == "yes" else window._btn_prompt_no
    other = window._btn_prompt_no if default == "yes" else window._btn_prompt_yes
    assert window.focusWidget() is expected
    assert expected.property("class") == "primary"  # marked as the answer to take
    assert other.property("class") is None
    window.shutdown()


def test_growing_failure_report_appears_once_in_activity(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import _ParserState, parse_topgrade_chunk

    window = RunWindow(Config(), command=_fake_command(tmp_path))
    state = _ParserState()
    for chunk in (
        "── Flatpak ──\n",
        "Flatpak failed: \n",
        "   0: Command failed: `flatpak update -y`\n",
        "   1: exit status: 1\n",
        "── Summary ──\n",
        "System update: OK\n",
        "Flatpak: FAILED\n",
    ):
        for event in parse_topgrade_chunk(state, chunk):
            window._on_session_event(event)

    text = window._activity.toPlainText()
    assert text.count("Flatpak failed") == 1
    assert text.count("exit status: 1") == 1
    assert "System update succeeded" in text
    window.close()


def test_run_outcome_warning_does_not_claim_transcript_is_incomplete(
    qapp,
    tmp_path,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import SessionFinished, TranscriptWarning

    window = RunWindow(Config(), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs")
    window._on_session_event(
        TranscriptWarning("Could not save the run outcome: disk full", transcript_incomplete=False)
    )
    window._on_session_event(SessionFinished(0, tmp_path / "run.log"))
    assert not window._warning_label.isHidden()
    assert window._warning_label.text() == "Could not save the run outcome: disk full"
    assert window.monitor_status == "Update complete"
    window.close()


def test_cancelled_run_keeps_transcript_warning_and_distinct_outcome(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from uptray.core.topgrade_session import TranscriptWarning

    window = _running_window(qtbot, tmp_path)
    window._on_session_event(TranscriptWarning("Transcript is incomplete: disk full"))
    monkeypatch.setattr(window, "confirm_stop", lambda: True)
    window._cancel()
    qtbot.waitUntil(lambda: window._returncode is not None)
    assert window.monitor_status == "Update cancelled"
    assert window._warning_label.isVisible()
    assert "disk full" in window._warning_label.text()
    assert window._btn_try_again.isVisible()
    window.close()


def test_log_open_failure_prevents_launch_and_reports_startup_error(
    qapp,
    qtbot,
    tmp_path,  # noqa: ANN001
) -> None:
    inaccessible = tmp_path / "file"
    inaccessible.write_text("this is not a directory")
    window = RunWindow(
        Config(),
        command=_fake_command(tmp_path),
        runs_dir=inaccessible,
    )
    with qtbot.waitSignal(window.finished) as result:
        window.show()
    assert result.args == [126]
    assert window.monitor_status == "Could not start"
    assert not window.is_active
    assert window._btn_try_again.isVisible()
    window.close()


def test_header_leads_with_the_state_and_holds_no_brand(
    qapp, qtbot, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    """The top-left used to be a static "Uptray" block; the state owns that spot now."""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    def pos(widget: QWidget) -> QPoint:
        return widget.mapTo(window, QPoint(0, 0))

    assert not [label for label in window.findChildren(QLabel) if label.text() == "Uptray"]
    assert pos(window._state_icon).x() == 16  # nothing sits left of the state
    assert pos(window._state_label).y() < pos(window._progress).y()
    assert pos(window._btn_steps).y() < pos(window._progress).y()  # toolbar shares the row
    assert pos(window._elapsed_label).y() > pos(window._btn_steps).y()  # elapsed sits below it
    elapsed_right = pos(window._elapsed_label).x() + window._elapsed_label.width()
    modes = window._mode_verbose.parentWidget()  # the segmented frame around the buttons
    assert modes is not None
    toolbar_right = pos(modes).x() + modes.width()
    assert abs(elapsed_right - toolbar_right) <= 1  # one right edge
    window.close()


def test_checked_toggle_is_a_quiet_on_state_not_the_primary_fill(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """Steps is a view toggle; filled with accent it read as the main action."""
    from PySide6.QtGui import QColor

    from uptray.gui.style import colors

    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert window._btn_steps.isChecked()
    image = window._btn_steps.grab().toImage()
    fill = image.pixelColor(4, image.height() // 2)
    tokens = colors()

    assert QColor(fill).name() != QColor(tokens["accent"]).name()
    assert QColor(fill).name() == QColor(tokens["card2"]).name()
    window.close()


def test_same_scope_estimate_and_slow_hint(qapp, qtbot, tmp_path: Path) -> None:  # noqa: ANN001
    from datetime import datetime, timezone

    from uptray.core.run_metadata import RunMetadata, metadata_path, save_metadata
    from uptray.core.topgrade_session import StepEvent

    log = tmp_path / "runs" / "previous.log"
    now = datetime.now(timezone.utc)
    record = RunMetadata(
        log, "Full update", now, now, 0, False, False, (), {"Slow": 20, "Next": 60},
    )
    save_metadata(metadata_path(log), record)
    window = _running_window(qtbot, tmp_path)
    try:
        assert "about 1 min left" in window._subtitle_label.text()
        assert "about 1 min left" in window.monitor_status
        window._step_started -= 45
        window._tick()
        assert "usually 20s, now " in window._subtitle_label.text()
        assert "about 1 min left" in window.monitor_status
        window._on_session_event(StepEvent("Slow", "ended", duration_s=45))
        assert window._step_items["Slow"].text() == "Slow\nCompleted · 45s"
        window._on_session_event(StepEvent("Firmware", "skipped", duration_s=0.0))
        assert window._step_items["Firmware"].text() == "Firmware\nSkipped"  # "0s" is noise
    finally:
        window.shutdown()


def test_subtitle_counts_steps_and_the_title_names_the_state(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """"Step 3" said how far in, not how many were done; the title never changed."""
    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        # The first step is the whole story, so the subtitle says no more than before.
        assert window._subtitle_label.text() == "Step 1 · In progress"
        assert window.windowTitle() == "Updating your computer — Uptray"

        window._on_session_event(StepEvent("Slow", "ended"))
        window._on_session_event(StepEvent("Second", "running"))
        assert window._subtitle_label.text() == "Step 2 · 1 completed · 1 running"

        window._on_session_event(StepEvent("Second", "failed"))
        window._on_session_event(StepEvent("Third", "running"))
        assert window._subtitle_label.text() == "Step 3 · 1 completed · 1 running · 1 failed"
    finally:
        window.shutdown()


def test_window_title_names_how_the_run_ended(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """The taskbar entry says the state, so a window behind others can be found by it."""
    failed = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path, fail=True),
        runs_dir=tmp_path / "runs",
    )
    qtbot.waitUntil(lambda: failed._returncode is not None, timeout=5000)
    assert failed.windowTitle() == "Update failed — Uptray"
    failed.close()

    done = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    qtbot.waitUntil(lambda: done._returncode is not None, timeout=5000)
    assert done.windowTitle() == "Update complete — Uptray"
    done.close()

    preview = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path),
        extra_args=["--dry-run"],
        runs_dir=tmp_path / "runs",
    )
    qtbot.waitUntil(lambda: preview._returncode is not None, timeout=5000)
    assert preview.windowTitle() == "Preview complete — Uptray"
    preview.close()


def test_retry_detail_omits_lines_that_are_not_reasons(qapp, qtbot, tmp_path) -> None:  # noqa: ANN001
    """The retry card used to explain a failure with the step's last output line, "61%"."""
    from uptray.core.topgrade_session import RetryPrompt, StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        window._on_session_event(StepEvent("Slow", "failed", latest_line="61%"))
        window._on_session_event(RetryPrompt("Slow"))
        assert window._prompt_label.text() == "Retry the Slow step?"
        assert window._prompt_detail.isHidden()

        window._on_session_event(
            StepEvent(
                "Slow",
                "failed",
                latest_line="61%",
                reason="Could not reach the remote repository",
            )
        )
        window._render_decision()
        assert window._prompt_detail.text() == "Could not reach the remote repository"
    finally:
        window.shutdown()


def test_menu_prompt_offers_a_button_per_key_with_the_tools_own_words(qapp, tmp_path) -> None:  # noqa: ANN001
    """pacdiff asks with "[v/m/s/r/o/q]"; each key is a button named by the line itself."""
    from uptray.core.topgrade_session import PromptRequest

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    written: list[str] = []
    window._pty_write = written.append  # type: ignore[method-assign]
    question = (
        "(V)iew, (M)erge, (S)kip, (R)emove pacnew, (O)verwrite with pacnew, (Q)uit: "
        "[v/m/s/r/o/q] "
    )

    window._on_session_event(PromptRequest(question=question, free_text=True))

    labels = [button.text() for button in window._prompt_key_buttons]
    assert labels == ["View", "Merge", "Skip", "Remove pacnew", "Overwrite with pacnew", "Quit"]
    assert window._prompt_hint.isHidden()
    window._prompt_key_buttons[3].click()
    assert written == ["r\n"]  # the key, as typing it would send it
    assert window._prompt_bar.isHidden()
    assert not window._prompt_key_buttons  # nothing of this menu outlives the question
    assert window._prompt_input.isHidden()
    window.close()


def test_menu_prompt_without_words_names_its_keys_by_letter(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import PromptRequest

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )

    prompt = PromptRequest(question="Which file to use? [v/s/r/o/q] ", free_text=True)
    window._on_session_event(prompt)

    # Nothing in the line says what the letters mean, so nothing is guessed.
    assert [button.text() for button in window._prompt_key_buttons] == ["V", "S", "R", "O", "Q"]
    assert window._prompt_input.isHidden()  # the keys are the whole answer
    window.close()


def test_prompt_that_advertises_a_default_says_what_enter_sends(qapp, tmp_path) -> None:  # noqa: ANN001
    from uptray.core.topgrade_session import PromptRequest

    window = RunWindow(
        Config(run_mode="simple"), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs"
    )
    window._on_session_event(
        PromptRequest(
            question="There are 2 providers for ghc: Enter a number (default=1): ",
            free_text=True,
        )
    )

    assert window._prompt_hint.text() == "Enter alone sends 1, the default."
    assert not window._prompt_hint.isHidden()
    assert not window._prompt_key_buttons
    window.close()


def test_a_prompt_on_a_visible_window_neither_raises_nor_activates_it(
    qapp, qtbot, tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    """The taskbar's attention mark replaces the raise and the focus request."""
    from uptray.core.topgrade_session import PromptRequest

    window = _running_window(qtbot, tmp_path)
    grabs: list[str] = []
    monkeypatch.setattr(window, "activateWindow", lambda: grabs.append("activate"))
    monkeypatch.setattr(window, "raise_", lambda: grabs.append("raise"))
    try:
        window._on_session_event(PromptRequest(question="Continue? [y/N]:"))

        assert grabs == []
        assert window.focusWidget() is window._btn_prompt_no
    finally:
        window.shutdown()


def _accent_pixels(widget: QWidget, accent: QColor) -> int:
    """Pixels of *widget* that are exactly the accent colour."""
    image = widget.grab().toImage()
    wanted = accent.name()
    return sum(
        image.pixelColor(x, y).name() == wanted
        for x in range(image.width())
        for y in range(image.height())
    )


def test_the_borderless_views_draw_their_own_focus_ring(qapp, qtbot, tmp_path) -> None:
    """Their local sheets drop the shared border, so each carries its own focus rule.

    Checked by pixels: an ``outline`` rule looked right in the sheet and painted
    a quarter of a ring on the steps list and nothing at all on the activity view.
    """
    window = _running_window(qtbot, tmp_path)
    try:
        accent = QColor(colors()["accent"])
        for view in (window._step_list, window._activity):
            assert view.width() > 20, view
            window.setFocus()
            qtbot.waitUntil(lambda view=view: not view.hasFocus())
            before = _accent_pixels(view, accent)

            view.setFocus()
            qtbot.waitUntil(view.hasFocus)

            # A running step's spinner is accent too; a 2px ring adds far more than that.
            ring = view.width() + view.height()
            assert _accent_pixels(view, accent) > before + ring, view
    finally:
        window.shutdown()


@pytest.mark.parametrize("code, cancelled", [(0, False), (1, False), (143, True)])
def test_unconfirmed_is_reserved_for_missing_results_after_exit(
    qapp, qtbot, tmp_path, code, cancelled,
) -> None:
    from uptray.core.topgrade_session import SessionFinished, StepEvent
    from uptray.gui.icons import status_pixmap

    window = _running_window(qtbot, tmp_path)
    try:
        window._on_session_event(StepEvent("Slow", "ended", duration_s=45))
        window._on_session_event(StepEvent("Second", "running"))
        item = window._step_items["Slow"]
        assert item.text() == "Slow\nCompleted · 45s"
        assert "Waiting for Topgrade" in item.toolTip()
        mark = item.icon().pixmap(16, 16).toImage()
        assert mark == status_pixmap("completed", 16).toImage()
        for kind in ("done", "unconfirmed", "skipped", "pending"):
            assert mark != status_pixmap(kind, 16).toImage()
        assert "Slow completed" in window._activity.toPlainText()
        assert "unconfirmed" not in window._activity.toPlainText().lower()

        window._finish(SessionFinished(
            returncode=code, cancelled=cancelled, log_path=tmp_path / "run.log",
        ))

        assert item.text() == "Slow\nUnconfirmed · 45s"
        assert window._step_items["Second"].text() == "Second\nUnconfirmed"
        for row in window._step_items.values():
            assert row.icon().pixmap(16, 16).toImage() == status_pixmap("unconfirmed").toImage()
            assert "ended without a result" in row.toolTip()
    finally:
        window.shutdown()


def test_summary_updates_the_original_rows_and_preserves_results_on_exit(
    qapp, qtbot, tmp_path,
) -> None:
    from uptray.core.topgrade_session import SessionFinished, _ParserState, parse_topgrade_chunk
    from uptray.gui.icons import status_pixmap

    window = RunWindow(Config(), command=_fake_command(tmp_path), runs_dir=tmp_path / "runs")
    state = _ParserState()
    try:
        for event in parse_topgrade_chunk(
            state, "── Firmware upgrades ──\n── Node Package Manager ──\n── Cargo ──\n"
        ):
            window._on_session_event(event)
        firmware = window._step_items["Firmware upgrades"]
        npm = window._step_items["Node Package Manager"]
        assert firmware.text().endswith("Completed")
        assert npm.text().endswith("Completed")

        for event in parse_topgrade_chunk(
            state, "── Summary ──\nFirmware: OK\nnpm: FAILED: offline\ncargo: SKIPPED\n"
        ):
            window._on_session_event(event)
        assert firmware.text() == "Firmware upgrades\nSucceeded"
        assert npm.text() == "Node Package Manager\nFailed"
        assert "offline" in npm.toolTip()
        assert window._step_list.count() == 3
        window._finish(SessionFinished(returncode=1, log_path=tmp_path / "run.log"))
        assert firmware.icon().pixmap(16, 16).toImage() == status_pixmap("done").toImage()
        assert npm.icon().pixmap(16, 16).toImage() == status_pixmap("failed").toImage()
        assert window._step_items["Cargo"].text() == "Cargo\nSkipped"
    finally:
        window.close()


def test_quiet_run_alert_uses_partial_output_and_can_snooze(
    qapp, qtbot, tmp_path, sent_messages, monkeypatch,
) -> None:
    from PySide6.QtWidgets import QMenu

    from uptray.core.topgrade_session import OutputChunk

    window = _running_window(qtbot, tmp_path)
    try:
        window.hide()
        window._last_output -= 290
        window._tick()
        assert window._quiet.isHidden()
        window._last_output -= 11
        window._tick()
        window._tick()
        assert window.isVisible()
        assert window._quiet.isVisible()
        assert window._quiet.exclude.isHidden()
        assert window._quiet.interrupt.isHidden()
        assert "Slow" in window._quiet.title.text()
        assert len(sent_messages) == 1
        assert "no new output" in sent_messages[0][1]
        window._quiet.inspect.click()
        assert window._stack.currentIndex() == 1
        assert window._quiet.isVisible()
        menu = window._quiet.findChild(QMenu)
        menu.actions()[1].trigger()
        window._tick()
        assert window._quiet.isHidden()
        window._remind_at -= 301
        window._tick()
        assert window._quiet.isVisible()
        window._on_session_event(OutputChunk("partial line without a newline"))
        window._tick()
        assert window._quiet.isHidden()
        assert "no new output" not in window._subtitle_label.text()
    finally:
        window.shutdown()


def test_quiet_alert_yields_to_questions_and_pagers(
    qapp, qtbot, tmp_path, sent_messages,
) -> None:
    from uptray.core.topgrade_session import PagerClosed, PagerOpened, PromptRequest

    window = _running_window(qtbot, tmp_path)
    try:
        window._last_output -= 330
        window._tick()
        assert window._quiet.isVisible()
        window._on_session_event(PagerOpened("less"))
        assert window._quiet.isHidden()
        window._last_output -= 600
        window._tick()
        assert window._quiet.isHidden()
        window._on_session_event(PagerClosed())
        window._tick()
        assert window._quiet.isHidden()
        window._on_session_event(PromptRequest("Continue? [y/N]"))
        window._last_output -= 600
        window._tick()
        assert window._quiet.isHidden()
        assert window._prompt_bar.isVisible()
    finally:
        window.shutdown()


def test_quiet_run_exclusion_requires_confirmation(
    qapp, qtbot, tmp_path, monkeypatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from uptray.core.topgrade_config import exclusion_path
    from uptray.core.topgrade_session import StepEvent

    window = _running_window(qtbot, tmp_path)
    try:
        window._on_session_event(StepEvent("Antigravity extensions", "running"))
        window._last_output -= 320
        window._tick()
        path = exclusion_path("Antigravity extensions")
        assert path.is_relative_to(tmp_path)
        assert window._quiet.exclude.isVisible()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
        window._quiet.exclude.click()
        assert not path.exists()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
        window._quiet.exclude.click()
        assert path.read_text() == '[misc]\ndisable = ["antigravity"]\n'
        assert window._quiet.exclude.isHidden()
        assert window._session.running
    finally:
        window.shutdown()


def test_quiet_run_rechecks_version_probe_after_confirmation(
    qapp, qtbot, tmp_path, monkeypatch,
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from uptray.core.topgrade_session import OutputChunk

    window = _running_window(qtbot, tmp_path)
    calls = []

    def probe(*, interrupt_pid=None):
        calls.append(interrupt_pid)
        return 42

    def resumed(*_):
        window._on_session_event(OutputChunk("working"))
        return QMessageBox.StandardButton.Yes

    try:
        monkeypatch.setattr(window._session, "version_probe", probe)
        window._last_output -= 320
        window._tick()
        assert window._quiet.interrupt.isVisible()
        assert "Antigravity" in window._quiet.title.text()
        monkeypatch.setattr(QMessageBox, "question", resumed)
        window._quiet.interrupt.click()
        assert calls == [None]
        window._last_output -= 320
        window._tick()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
        window._quiet.interrupt.click()
        assert calls == [None, None, 42]
        assert not window._quiet.interrupt.isEnabled()
    finally:
        window.shutdown()
def test_failed_run_shows_failure_summary_and_copies_diagnostics(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    from PySide6.QtWidgets import QApplication

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    window = RunWindow(
        Config(run_mode="simple"),
        command=_fake_command(tmp_path, fail=True),
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert not window._failure_card.isHidden()
    summary = window._failure_summary.text()
    assert "Exit code 2" in summary
    assert "Full update" in summary
    assert "Failed step(s): Broken" in summary
    assert "Broken: disk full" in summary
    assert window._btn_retry_failed.isHidden()  # Broken has no --only equivalent

    window._copy_diagnostics()
    copied = QApplication.clipboard().text()
    assert "Scope: Full update" in copied
    assert "Failed step(s): Broken" in copied
    assert "Exit code: 2" in copied
    assert "Duration: " in copied
    assert "Broken: disk full" in copied
    assert f"Log: {window._log_path}" in copied
    window.close()


def test_failure_card_falls_back_to_log_tail_without_a_parsed_error(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    script = tmp_path / "raw_fail.sh"
    script.write_text("#!/bin/sh\nprintf 'unstructured failure tail\\n'\nexit 3\n")
    window = RunWindow(
        Config(run_mode="simple"),
        command=["/bin/sh", str(script)],
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert not window._failure_card.isHidden()
    assert "unstructured failure tail" in window._failure_summary.text()
    assert "Failed step(s): unknown" in window._failure_summary.text()
    window.close()


def test_failed_step_retry_runs_only_the_mapped_step(
    qapp,
    qtbot,
    tmp_path,
    monkeypatch,  # noqa: ANN001
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    script = tmp_path / "system_fail.sh"
    script.write_text(
        "#!/bin/sh\n"
        "printf '\\n── 12:00:00 - System update ──────────\\n'\n"
        "printf 'System update failed: mirror broken\\n'\n"
        "exit 2\n",
        encoding="utf-8",
    )
    window = RunWindow(
        Config(run_mode="simple"),
        command=["/bin/sh", str(script)],
        runs_dir=tmp_path / "runs",
    )
    window.show()
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    assert not window._btn_retry_failed.isHidden()
    assert "mirror broken" in window._failure_summary.text()

    window._btn_retry_failed.click()
    assert window._extra_args == ["--only", "system"]
    assert window._scope == "Update system packages (pacman + AUR)"
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)

    window._try_again()
    assert window._extra_args == []
    assert window._scope == "Full update"
    qtbot.waitUntil(lambda: window._returncode is not None, timeout=5000)
    window.close()


def test_npm_redraws_do_not_delay_or_dismiss_the_quiet_alert(
    qapp, qtbot, tmp_path, monkeypatch, sent_messages,
) -> None:
    from types import SimpleNamespace

    from uptray.core.topgrade_session import OutputChunk, _ParserState, parse_topgrade_chunk
    from uptray.gui import run_window

    window = _running_window(qtbot, tmp_path)
    # Start on a whole second so a 300s advance cannot round down to 299.999…
    now = round(window._last_output)
    monkeypatch.setattr(run_window, "time", SimpleNamespace(monotonic=lambda: now))
    written = []
    monkeypatch.setattr(window._term, "write", written.append)
    parser = _ParserState()

    def feed(chunk: str) -> None:
        window._on_session_event(OutputChunk(chunk))
        for event in parse_topgrade_chunk(parser, chunk):
            window._on_session_event(event)

    try:
        window._set_mode("verbose")
        feed("── Node Package Manager ──\r\n")
        written.clear()
        window.hide()
        frame = "\x1b[1G\x1b[0K⠋"
        now += 299
        feed(frame[:2])
        feed(frame[2:])
        window._tick()
        assert window._quiet.isHidden()
        assert "no new output for 4:59" in window._subtitle_label.text()

        now += 1
        feed(frame + "\r\n")  # also produces a parsed StepEvent for the redraw
        window._tick()
        assert window._quiet.isVisible()
        assert "Node Package Manager" in window._quiet.title.text()
        assert "5:00" in window._quiet.title.text()
        assert "".join(written) == frame * 2 + "\r\n"
        feed(frame)
        assert window._quiet.isVisible()
        assert len(sent_messages) == 1

        window._snooze_quiet(300)
        now += 299
        feed(frame)
        window._tick()
        assert window._quiet.isHidden()
        now += 1
        window._tick()
        assert window._quiet.isVisible()
        feed(frame + "Downloading 53%" + frame)
        assert window._quiet.isHidden()
        assert window._last_output == now
        now += 300
        window._tick()
        assert window._quiet.isVisible()
        window._snooze_quiet(0)
        now += 600
        feed(frame)
        window._tick()
        assert window._quiet.isHidden()
        assert window._remind_at == float("inf")
        feed("npm done")
        assert window._remind_at == 0
    finally:
        window.shutdown()
