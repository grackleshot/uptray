"""Tests for the PTY topgrade session and output parser."""

from __future__ import annotations

import codecs
import os
import pty
import re
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

from uptray.core import topgrade_session
from uptray.core.run_history import list_runs
from uptray.core.topgrade_session import (
    _MAX_DANGLING,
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
    _ParserState,
    _yes_no_prompt,
    build_diagnose_prompt,
    list_run_logs,
    pager_among_descendants,
    parse_idle,
    parse_topgrade_chunk,
    strip_ansi,
)


def test_strip_ansi_removes_color_codes() -> None:
    assert strip_ansi("\x1b[1m── 12:00:00 - System update ────\x1b[0m") == (
        "── 12:00:00 - System update ────"
    )


def test_parser_detects_steps_results_and_retry() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        "\n── 12:00:00 - System update ────────────────\n"
        "reading package lists\n"
        "── 12:00:01 - Flatpak ───────────────────────\n"
        "System update: FAILED\n"
        "Retry? (y)es/(N)o/(s)hell/(q)uit",
    )

    running = [
        e for e in events
        if isinstance(e, StepEvent) and e.name == "System update" and e.status == "running"
    ]
    failed = [
        e for e in events
        if isinstance(e, StepEvent) and e.name == "System update" and e.status == "failed"
    ]
    assert running
    assert failed
    assert any(isinstance(e, RetryPrompt) for e in events)
    assert state.failed_step == "System update"


def test_parser_plain_separator_and_skip() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(state, "―― rustup ――\nrustup: SKIPPED: not installed\n")
    assert any(
        isinstance(e, StepEvent) and e.name == "rustup" and e.status == "running"
        for e in events
    )
    assert any(isinstance(e, StepEvent) and e.status == "skipped" for e in events)


def test_parser_retains_topgrade_error_chain_through_retry_and_summary() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        "── 21:28:55 - Monitor fixture ──\r\n"
        "Monitor fixture failed: \r\n"
        "   0: \x1b[91mCommand failed: `/bin/sh -c 'sleep 0.4 && false'`\x1b[0m\r\n"
        "   1: \x1b[91m`/bin/sh` failed: exit status: 1\x1b[0m\r\n\r\n"
        "Location:\r\n"
        "   \x1b[35msrc/steps/generic.rs\x1b[0m:1637\x1b]0;Topgrade - Awaiting user\a\r\n"
        "Retry? (y)es/(N)o/(s)hell/(q)uit",
    )
    (retry,) = [event for event in events if isinstance(event, RetryPrompt)]
    assert retry.step_name == "Monitor fixture"
    events.extend(parse_topgrade_chunk(
        state, "\r\n── 21:28:55 - Summary ──\r\nMonitor fixture: FAILED\r\n",
    ))
    steps = [event for event in events if isinstance(event, StepEvent)]
    failed = [event for event in steps if event.status == "failed"]
    expected_reason = (
        "0: Command failed: `/bin/sh -c 'sleep 0.4 && false'`\n"
        "1: `/bin/sh` failed: exit status: 1\n"
        "Location:\nsrc/steps/generic.rs:1637"
    )
    assert failed[-2].reason == failed[-1].reason == expected_reason
    assert {event.name for event in steps} == {"Monitor fixture"}
    assert not any(event.status == "succeeded" for event in steps)
    assert state.failed_step == "Monitor fixture"


def test_child_command_failure_line_is_not_a_step_and_keeps_prompts() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        "── 12:00:00 - AUR ──\n"
        "gpg: keyserver receive failed: No data\n"
        ":: Import PGP key ABCD? [Y/n] ",
    )
    assert [e.question for e in events if isinstance(e, PromptRequest)] == [
        ":: Import PGP key ABCD? [Y/n]"
    ]
    assert state.steps == {"AUR": "running"}
    assert state.failed_step is None


def test_summary_resolves_retried_failure_and_ignores_unrelated_step_rows() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        "── Demo ──\n"
        "some subprocess: OK\n"
        "Demo failed: first attempt failed\n"
        "Retry? (y)es/(N)o/(s)hell/(q)uit\n"
        "── Demo ──\n"
        "── Summary ──\n"
        "Demo: OK\n",
    )
    assert state.steps == {"Demo": "succeeded"}
    assert state.failed_step is None
    assert [
        event.latest_line for event in events
        if isinstance(event, StepEvent) and event.status == "succeeded"
    ] == ["Demo: OK"]


def test_step_outcome_stays_unconfirmed_until_summary() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state, "── Demo ──\nwork\n── Flatpak ──\n── Summary ──\nDemo: FAILED\nFlatpak: OK\n",
    )
    assert [
        event.status for event in events
        if isinstance(event, StepEvent) and event.name == "Demo"
    ] == ["running", "running", "ended", "failed"]
    assert state.steps == {"Demo": "failed", "Flatpak": "succeeded"}


@pytest.mark.parametrize(
    "header",
    [
        "── 22:52:35 - Sudo ──────────────",
        "── Sudo ──────────────",
        "―― 22:52:35 - Sudo ――",
        "―― Sudo ――",
        "generic.rs:871―― 22:52:35 - Sudo ――",
    ],
)
def test_parser_step_name_never_includes_timestamp(header: str) -> None:
    events = parse_topgrade_chunk(_ParserState(), f"{header}\n")
    names = [e.name for e in events if isinstance(e, StepEvent)]
    assert names == ["Sudo"]


def test_parser_separator_wins_over_unanswered_prompt_on_same_line() -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        ":: Do you want to remove all saved diffs? [Y/n]: ―― 23:08:07 - pacdiff check ――\n",
    )
    assert not any(isinstance(e, PromptRequest) for e in events)
    assert state.current_step == "pacdiff check"


def test_session_writes_log_and_emits_finish(tmp_path: Path) -> None:
    events: list[object] = []
    script = tmp_path / "fake_topgrade.sh"
    script.write_text(
        "#!/bin/sh\n"
        "printf '\\n── 12:00:00 - Demo ──────────\\n'\n"
        "printf 'working\\n'\n"
        "printf 'Demo: OK\\n'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    log_path = tmp_path / "runs" / "test.log"
    session = TopgradeSession(
        ["/bin/sh", str(script)],
        log_path=log_path,
        enable_askpass=False,
        on_event=events.append,
    )
    session.start()
    code = session.wait(timeout=5)
    session.close()

    assert code == 0
    assert log_path.is_file()
    assert "Demo" in log_path.read_text(encoding="utf-8", errors="replace")
    assert any(isinstance(e, OutputChunk) for e in events)
    assert any(isinstance(e, SessionFinished) and e.returncode == 0 for e in events)


def test_session_opens_transcript_before_spawning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocked_path = tmp_path / "directory.log"
    blocked_path.mkdir()
    session = TopgradeSession(["/bin/true"], log_path=blocked_path, enable_askpass=False)

    def unexpected_fork() -> tuple[int, int]:
        pytest.fail("fork ran despite transcript open failure")

    monkeypatch.setattr(pty, "fork", unexpected_fork)
    with pytest.raises(IsADirectoryError):
        session.start()
    assert not session.running


def test_full_transcript_does_not_interrupt_output_input_or_exit(tmp_path: Path) -> None:
    full = Path("/dev/full")
    if not full.exists():
        pytest.skip("requires /dev/full")
    prompted = threading.Event()
    events: list[object] = []

    def collect(event: object) -> None:
        events.append(event)
        if isinstance(event, PromptRequest):
            prompted.set()

    session = TopgradeSession(
        ["/bin/sh", "-c", "printf 'Continue? [Y/n] '; read reply; echo Answer: \"$reply\"; exit 2"],
        log_path=full,
        runs_dir=tmp_path,
        enable_askpass=False,
        on_event=collect,
        extra_args=["--only", "flatpak"],
    )
    session.start()
    try:
        assert prompted.wait(5)
        session.write("y\n")
        assert session.wait(timeout=5) == 2
    finally:
        session.close()

    (warning,) = [event for event in events if isinstance(event, TranscriptWarning)]
    assert warning.transcript_incomplete
    (finished,) = [event for event in events if isinstance(event, SessionFinished)]
    assert finished.returncode == 2
    assert finished.transcript_incomplete
    assert "Answer: y" in "".join(e.text for e in events if isinstance(e, OutputChunk))
    (run,) = list_runs(tmp_path)
    assert run.outcome == "failed"
    assert run.returncode == 2
    assert run.transcript_incomplete
    assert run.scope == "Update Flatpak"


@pytest.mark.parametrize("operation", ["write", "close"])
def test_transcript_errors_do_not_change_child_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str,
) -> None:
    events: list[object] = []
    log_path = tmp_path / "test.log"

    class BrokenLog:
        closed = False

        def write(self, data: bytes) -> int:
            if operation == "write":
                raise OSError("transcript write failed")
            return len(data)

        def flush(self) -> None:
            pass

        def close(self) -> None:
            self.closed = True
            if operation == "close":
                raise OSError("transcript close failed")

    log_file = BrokenLog()

    def fake_open(path: Path) -> BrokenLog:
        assert path == log_path
        return log_file

    monkeypatch.setattr("uptray.core.topgrade_session._open_private_append", fake_open)
    session = TopgradeSession(
        ["/bin/sh", "-c", "echo output; exit 3"],
        log_path=log_path,
        enable_askpass=False,
        on_event=events.append,
    )
    session.start()
    try:
        assert session.wait(timeout=5) == 3
    finally:
        session.close()
    assert log_file.closed
    assert len([e for e in events if isinstance(e, TranscriptWarning)]) == 1
    (finish,) = [e for e in events if isinstance(e, SessionFinished)]
    assert finish.transcript_incomplete
    assert finish.returncode == 3
    assert "output" in "".join(e.text for e in events if isinstance(e, OutputChunk))


def test_parser_failure_keeps_the_terminal_and_log_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready = threading.Event()
    events: list[object] = []

    def collect(event: object) -> None:
        events.append(event)
        if isinstance(event, TranscriptWarning):
            ready.set()

    def broken_parse(_state: _ParserState, _text: str) -> list[object]:
        raise ValueError("bad parser state")

    monkeypatch.setattr(topgrade_session, "parse_topgrade_chunk", broken_parse)
    session = TopgradeSession(
        ["/bin/sh", "-c", "printf 'Waiting '; read reply; echo Input: \"$reply\"; exit 4"],
        runs_dir=tmp_path,
        enable_askpass=False,
        on_event=collect,
    )
    session.start()
    try:
        assert ready.wait(5)
        session.write("test\n")
        assert session.wait(timeout=5) == 4
    finally:
        session.close()
    (warning,) = [event for event in events if isinstance(event, TranscriptWarning)]
    (finish,) = [event for event in events if isinstance(event, SessionFinished)]
    assert not warning.transcript_incomplete
    assert not finish.transcript_incomplete
    assert "Input: test" in session.log_path.read_text()


def test_session_cancel_kills_process_group(tmp_path: Path) -> None:
    events: list[object] = []
    script = tmp_path / "sleep.sh"
    script.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
    script.chmod(0o755)
    session = TopgradeSession(
        ["/bin/sh", str(script)],
        log_path=tmp_path / "cancel.log",
        enable_askpass=False,
        on_event=events.append,
    )
    session.start()
    time.sleep(0.2)
    session.cancel()
    code = session.wait(timeout=5)
    session.close()

    assert code is not None and code != 0
    (finished,) = [event for event in events if isinstance(event, SessionFinished)]
    assert finished.cancelled
    (run,) = list_runs(tmp_path)
    assert run.outcome == "cancelled"
    assert run.returncode == code


def test_cancel_sigkills_when_process_group_outlives_leader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even after the session leader exits, cancel must SIGKILL remaining group members."""
    import signal

    session = TopgradeSession(
        ["/bin/true"],
        log_path=Path("/tmp/unused-cancel.log"),
        enable_askpass=False,
    )
    session._pid = 4242
    signals: list[int] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        assert pgid == 4242
        signals.append(sig)

    def fake_alive(_pgid: int) -> bool:
        # Stay alive until SIGKILL has been delivered.
        return signal.SIGKILL not in signals

    # Advance the cancel deadlines immediately.
    ticks = {"n": 0}

    def fake_monotonic() -> float:
        ticks["n"] += 1
        return float(ticks["n"])

    monkeypatch.setattr(os, "killpg", fake_killpg)
    monkeypatch.setattr(session, "_wait_nonblocking", lambda: 0)
    monkeypatch.setattr(session, "_process_group_alive", fake_alive)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(time, "monotonic", fake_monotonic)

    session.cancel()

    assert signal.SIGTERM in signals
    assert signal.SIGKILL in signals


def test_list_run_logs_newest_first(tmp_path: Path) -> None:
    older = tmp_path / "a.log"
    newer = tmp_path / "b.log"
    older.write_text("old", encoding="utf-8")
    time.sleep(0.05)
    newer.write_text("new", encoding="utf-8")
    os.utime(older, (1, 1))
    assert list_run_logs(tmp_path)[0] == newer


def test_diagnose_prompt_includes_log_and_step(tmp_path: Path) -> None:
    log = tmp_path / "run.log"
    log.write_text("boom", encoding="utf-8")
    prompt = build_diagnose_prompt(returncode=1, failed_step="pacman", log_path=log)
    assert "pacman" in prompt
    assert str(log) in prompt
    assert "1" in prompt


def test_session_default_log_paths_are_unique(tmp_path: Path) -> None:
    a = TopgradeSession(["/bin/true"], runs_dir=tmp_path, enable_askpass=False)
    b = TopgradeSession(["/bin/true"], runs_dir=tmp_path, enable_askpass=False)
    assert a.log_path != b.log_path


def test_sudo_askpass_wrapper_invokes_real_sudo_with_dash_a(tmp_path: Path) -> None:
    from uptray.core.topgrade_session import _sudo_askpass_wrapper_dir

    real = tmp_path / "real-sudo"
    real.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n", encoding="utf-8")
    real.chmod(0o755)
    wrap_dir = Path(_sudo_askpass_wrapper_dir(str(real), tmp_path))
    wrapped = wrap_dir / "sudo"
    assert wrapped.is_file()
    import subprocess

    out = subprocess.check_output([str(wrapped), "pacman", "-Syu"], text=True)
    assert out.splitlines() == ["-A", "pacman", "-Syu"]


def test_incremental_utf8_decode_preserves_step_separator() -> None:
    """A UTF-8 box-drawing char split across reads must still parse as a step."""
    raw = "\n── 12:00:00 - Demo ──────────\n".encode()
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    state = _ParserState()
    events: list[object] = []
    # Split inside the first U+2500 (e2 94 80).
    for chunk in (raw[:2], raw[2:3], raw[3:]):
        text = decoder.decode(chunk)
        if text:
            events.extend(parse_topgrade_chunk(state, text))
    tail = decoder.decode(b"", final=True)
    if tail:
        events.extend(parse_topgrade_chunk(state, tail))
    assert any(
        isinstance(event, StepEvent) and event.name == "Demo" and event.status == "running"
        for event in events
    )



def test_parser_detects_and_clears_yn_prompts() -> None:
    """Bracket-style prompts surface once, then clear when output resumes."""
    state = _ParserState()
    # Prompt arrives without a trailing newline, as PTYs usually deliver it.
    events = parse_topgrade_chunk(state, "── 12:00:00 - paru cleanup ──\n")
    events += parse_topgrade_chunk(state, "Clean ALL AUR packages from cache? [y/N]: ")
    prompts = [event for event in events if isinstance(event, PromptRequest)]
    assert [p.question for p in prompts] == ["Clean ALL AUR packages from cache? [y/N]:"]

    # The same prompt text again must not re-announce.
    events = parse_topgrade_chunk(state, "")
    assert not [event for event in events if isinstance(event, PromptRequest)]

    # Typed answer echoes back: the prompt clears exactly once.
    events = parse_topgrade_chunk(state, "y\r\n")
    assert any(isinstance(event, PromptCleared) for event in events)
    assert not any(isinstance(event, PromptRequest) for event in events)


def test_parser_new_prompt_supersedes_previous() -> None:
    """A pending announcement clears when the next question appears."""
    state = _ParserState()
    parse_topgrade_chunk(state, "Remove saved diffs? [Y/n]: ")
    # Answer arrives in the next chunk, immediately followed by a new prompt.
    events = parse_topgrade_chunk(state, "n\nClean cache too? [y/N]: ")
    assert any(isinstance(event, PromptCleared) for event in events)
    questions = [
        event.question for event in events if isinstance(event, PromptRequest)
    ]
    assert questions == ["Clean cache too? [y/N]:"]


@pytest.mark.parametrize(
    ("chunk", "question", "free_text"),
    [
        (":: Proceed with installation? [Y/n] ", ":: Proceed with installation? [Y/n]", False),
        (
            "(V)iew, (S)kip, (R)emove pacnew, (O)verwrite with pacnew, (Q)uit: [v/s/r/o/q] ",
            "(V)iew, (S)kip, (R)emove pacnew, (O)verwrite with pacnew, (Q)uit: [v/s/r/o/q]",
            True,
        ),
        ("Enter a number (default=1): ", "Enter a number (default=1):", True),
        ("==> [N]one [A]ll [Ab]ort\n==> ", "==> [N]one [A]ll [Ab]ort", True),
    ],
)
def test_parser_flags_prompts_that_need_typed_answers(
    chunk: str, question: str, free_text: bool
) -> None:
    state = _ParserState()
    events = parse_topgrade_chunk(state, chunk) + parse_idle(state)
    prompts = [e for e in events if isinstance(e, PromptRequest)]
    assert [(p.question, p.free_text) for p in prompts] == [(question, free_text)]


def test_menu_prompt_waits_for_idle_so_split_reads_are_not_prompts() -> None:
    state = _ParserState()
    first = parse_topgrade_chunk(state, "building\n==>")
    rest = parse_topgrade_chunk(state, " Making package: foo 1.0\n")
    assert not any(isinstance(e, (PromptRequest, PromptCleared)) for e in first + rest)


def test_terminal_control_output_does_not_clear_pending_menu_prompt() -> None:
    state = _ParserState()
    parse_topgrade_chunk(state, "Enter a number (default=1): ")
    assert parse_idle(state)

    events = parse_topgrade_chunk(state, "\x1b[?25h") + parse_idle(state)

    assert events == []


def test_parser_ignores_dangling_non_prompt_output() -> None:
    events = parse_topgrade_chunk(_ParserState(), "compiling foo [release]")
    assert not any(isinstance(e, PromptRequest) for e in events)


@pytest.mark.parametrize(
    "text",
    [
        ":: Proceed with installation? [Y/n] ",
        "Clean cache? [yes/no]",
        "Replace? [y/N/?]",
        "Continue? [(y)es/(N)o] ",
        "Install [extra] first, then proceed? [y/N]",
        "not a prompt [n/y]",
        "menu only [v/s/r/o/q]: ",
        "unclosed [Y/n",
        "no bracket y/n",
        "[Y/n] [y/N]",
        "[[y/n]",
    ],
)
def test_yes_no_prompt_finds_the_bracket_the_pattern_found(text: str) -> None:
    """The scan replaced a regex; it must pick the same bracket, and the same one first."""
    pattern = re.compile(r"\[[^\]]*[Yy][^\]]*/[^\]]*[Nn][^\]]*\]")
    match = pattern.search(text)

    expected = None if match is None else (match.start(), match.end())

    assert _yes_no_prompt(text) == expected


def test_screen_redraws_without_a_line_end_cannot_stall_the_parser() -> None:
    """An agent's terminal never ends a line and, in prose, may never close a
    bracket. On 17 KB of that the yes/no pattern took minutes, on the reader
    thread, with the GIL: the app froze. A closing bracket lets a pattern off
    early, so the stream has none.
    """
    redraw = (
        "\x1b[1;1H\x1b[38;5;75;49m>_ OpenAI Codex v0.178.0\x1b[0m\x1b[K\x1b[2;1H"
        ' disable = [ "self_update", the only entry you need: yes/no and/or y/n, not ready yet'
    )
    assert "]" not in strip_ansi(redraw)
    stream = redraw * (256 * 4096 // len(redraw) + 1)
    state = _ParserState()

    started = time.perf_counter()
    for offset in range(0, len(stream), 4096):
        parse_topgrade_chunk(state, stream[offset : offset + 4096])
        # Checked as it goes: without the cap this fails at once instead of hanging.
        assert len(state.buffer) <= _MAX_DANGLING
    elapsed = time.perf_counter() - started

    assert elapsed < 5.0, f"parsing 1 MB of screen redraws took {elapsed:.1f} s"


def test_a_prompt_at_the_end_of_a_long_redraw_is_still_seen() -> None:
    """Capping the dangling line must keep its end, which is where a prompt is."""
    state = _ParserState()
    parse_topgrade_chunk(state, "\x1b[K" + "x" * (3 * _MAX_DANGLING))

    events = parse_topgrade_chunk(state, " Proceed with installation? [Y/n]: ")

    questions = [e.question for e in events if isinstance(e, PromptRequest)]
    assert len(questions) == 1
    assert questions[0].endswith("Proceed with installation? [Y/n]:")
    assert len(questions[0]) <= _MAX_DANGLING + len(" Proceed with installation? [Y/n]: ")


def test_session_can_leave_its_output_unparsed(tmp_path: Path) -> None:
    """For a program whose output is not topgrade's: raw output and the finish only."""
    script = tmp_path / "not_topgrade.sh"
    script.write_text(
        "#!/bin/sh\n"
        "printf '\\n── 12:00:00 - Demo ──────────\\n'\n"
        "printf 'Continue? [Y/n]: y\\n'\n"
        "printf 'Demo: FAILED\\n'\n"
        "exit 0\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    events: list[object] = []
    session = TopgradeSession(
        ["/bin/sh", str(script)],
        log_path=tmp_path / "runs" / "agent.log",
        enable_askpass=False,
        parse_output=False,
        on_event=events.append,
    )
    session.start()
    session.wait(timeout=5)
    session.close()

    kinds = {type(event) for event in events}
    assert {OutputChunk, SessionFinished} <= kinds
    assert not kinds & {StepEvent, PromptRequest, PromptCleared, RetryPrompt}
    assert session.failed_step is None
    assert "Continue? [Y/n]" in _output_text(events)


def test_diagnose_prompt_includes_reason_when_known(tmp_path: Path) -> None:
    prompt = build_diagnose_prompt(
        returncode=1, failed_step="npm", log_path=tmp_path / "x.log", reason="EACCES"
    )
    assert "EACCES" in prompt
    assert "Reason" not in build_diagnose_prompt(
        returncode=1, failed_step="npm", log_path=tmp_path / "x.log"
    )


def test_private_runtime_dir_rejects_shared_or_missing_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uptray.core.topgrade_session import private_runtime_dir

    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(private))
    assert private_runtime_dir() == private
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    assert private_runtime_dir() is None
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert private_runtime_dir() is None


def test_askpass_expires_only_the_unanswered_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(topgrade_session, "_ASKPASS_TIMEOUT_S", 0.01)
    events: list[object] = []
    session = TopgradeSession(
        ["/bin/true"], runs_dir=tmp_path, enable_askpass=False, on_event=events.append,
    )

    helper, server = socket.socketpair()
    with helper:
        helper.sendall(b"Password for the first request:")
        session._handle_askpass_conn(server)
        assert helper.recv(4096) == b""

    request, expired = events
    assert isinstance(request, AskpassRequest)
    assert expired == AskpassExpired(request_id=request.request_id)
    assert request.request_id not in session._askpass_replies


def test_sudo_helpers_never_use_a_predictable_tmp_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    import stat

    from uptray.core import topgrade_session

    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    topgrade_session._private_dir.cache_clear()
    try:
        base = topgrade_session._private_dir()
        assert base != Path(f"/tmp/uptray-{os.getuid()}")
        assert stat.S_IMODE(base.stat().st_mode) == 0o700
        assert base.stat().st_uid == os.getuid()
    finally:
        topgrade_session._private_dir.cache_clear()


def test_session_does_not_use_forkpty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import warnings

    def fail_forkpty(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("forkpty should not be used")

    monkeypatch.setattr("uptray.core.topgrade_session.pty.fork", fail_forkpty)
    stop = threading.Event()
    threading.Thread(target=stop.wait, daemon=True).start()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        session = TopgradeSession(
            ["/bin/echo", "hi"], runs_dir=tmp_path, enable_askpass=False
        )
        session.start()
        assert session.wait(timeout=5) == 0
        session.close()
    stop.set()
    assert not any("forkpty" in str(item.message) for item in caught)


def test_transcript_and_runs_directory_are_private(tmp_path: Path) -> None:
    import stat

    runs = tmp_path / "runs"
    runs.mkdir(mode=0o755)
    log_path = runs / "explicit.log"
    log_path.write_bytes(b"old\n")
    log_path.chmod(0o644)
    session = TopgradeSession(
        ["/bin/echo", "secret"],
        log_path=log_path,
        runs_dir=runs,
        enable_askpass=False,
    )
    session.start()
    session.wait(timeout=5)
    session.close()

    assert stat.S_IMODE(runs.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert "secret" in log_path.read_text(encoding="utf-8")


def test_askpass_helpers_are_removed_when_the_session_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uptray.core import topgrade_session

    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    topgrade_session._private_dir.cache_clear()
    try:
        session = TopgradeSession(
            ["/bin/true"], runs_dir=tmp_path / "runs", enable_askpass=True
        )
        session.start()
        session.wait(timeout=5)
        session.close()
        assert list(runtime.glob("uptray-*")) == []
    finally:
        topgrade_session._private_dir.cache_clear()


def test_failed_spawn_removes_askpass_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uptray.core import topgrade_session

    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    topgrade_session._private_dir.cache_clear()
    try:
        session = TopgradeSession(
            ["/no/such/uptray-command"], runs_dir=tmp_path / "runs"
        )
        with pytest.raises(OSError):
            session.start()
        assert list(runtime.glob("uptray-*")) == []
    finally:
        topgrade_session._private_dir.cache_clear()


def test_initial_pty_size_reaches_child(tmp_path: Path) -> None:
    events: list[object] = []
    session = TopgradeSession(
        ["/bin/sh", "-c", "stty size"], runs_dir=tmp_path,
        on_event=events.append, enable_askpass=False,
    )
    session.resize(31, 67)
    session.start()
    session.wait(timeout=5)
    assert session.returncode == 0
    output = "".join(e.text for e in events if isinstance(e, OutputChunk))
    assert "31 67" in output
    session.close()


@pytest.mark.parametrize("ending", ["\r", "\r\n", "\n"])
def test_progress_redraws_emit_live_steps(ending: str) -> None:
    state = _ParserState()
    parse_topgrade_chunk(state, "── System update ──\n")
    for percent in (10, 50, 100):
        events = parse_topgrade_chunk(state, f"checking {percent}%{ending}")
        steps = [e for e in events if isinstance(e, StepEvent)]
        assert steps[-1].latest_line == f"checking {percent}%"
        assert steps[-1].name == "System update"


def test_progress_redraws_in_one_chunk_do_not_concatenate() -> None:
    state = _ParserState()
    parse_topgrade_chunk(state, "── System update ──\n")
    events = parse_topgrade_chunk(state, "checking 10%\rchecking 50%\rchecking 100%\r\n")
    steps = [e for e in events if isinstance(e, StepEvent)]
    assert [e.latest_line for e in steps] == ["checking 10%", "checking 50%", "checking 100%"]


def test_progress_prefixed_with_cr_can_end_mid_chunk() -> None:
    state = _ParserState()
    parse_topgrade_chunk(state, "── System update ──\n")
    assert not parse_topgrade_chunk(state, "\rchecking 5")
    events = parse_topgrade_chunk(state, "0%")
    steps = [e for e in events if isinstance(e, StepEvent)]
    assert steps[-1].latest_line == "checking 50%"
    events = parse_topgrade_chunk(state, "\r\nnext phase\n")
    steps = [e for e in events if isinstance(e, StepEvent)]
    assert steps[-1].latest_line == "next phase"


def _output_text(events: list[object]) -> str:
    return "".join(event.text for event in events if isinstance(event, OutputChunk))


def test_child_has_a_controlling_terminal(tmp_path: Path) -> None:
    import sys

    events: list[object] = []
    child = (
        "import os,signal,sys,time\n"
        "signal.signal(signal.SIGWINCH, lambda *_a: ("
        "sys.stdout.write('WINCH\\n'), sys.stdout.flush()))\n"
        "signal.signal(signal.SIGINT, lambda *_a: ("
        "sys.stdout.write('INT\\n'), sys.stdout.flush(), sys.exit(0)))\n"
        "os.close(os.open('/dev/tty', os.O_RDWR))\n"
        "sys.stdout.write('TTY\\n')\n"
        "sys.stdout.flush()\n"
        "time.sleep(3)\n"
        "sys.exit(2)\n"
    )
    session = TopgradeSession(
        [sys.executable, "-c", child],
        runs_dir=tmp_path,
        on_event=events.append,
        enable_askpass=False,
    )
    session.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "TTY" not in _output_text(events):
            time.sleep(0.05)
        assert "TTY" in _output_text(events)
        session.resize(40, 120)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and "WINCH" not in _output_text(events):
            time.sleep(0.05)
        assert "WINCH" in _output_text(events)
        session.write("\x03")
        assert session.wait(timeout=5) == 0
        assert "INT" in _output_text(events)
    finally:
        session.close()


def test_created_run_parents_are_private(tmp_path: Path) -> None:
    import stat

    runs = tmp_path / "runs" / "agents"
    session = TopgradeSession(["/bin/true"], runs_dir=runs, enable_askpass=False)
    session.start()
    session.wait(timeout=5)
    session.close()

    assert stat.S_IMODE((tmp_path / "runs").stat().st_mode) == 0o700
    assert stat.S_IMODE(runs.stat().st_mode) == 0o700


def test_legacy_askpass_files_for_dead_pids_are_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    dead_pid = 1 << 22
    assert not Path(f"/proc/{dead_pid}").exists()
    (runtime / f"uptray-askpass-{dead_pid}.sh").write_text("old\n", encoding="utf-8")
    wrap = runtime / f"uptray-sudo-wrap-{dead_pid}"
    wrap.mkdir()
    (wrap / "sudo").write_text("old\n", encoding="utf-8")
    live = runtime / f"uptray-askpass-{os.getpid()}.sh"
    live.write_text("live\n", encoding="utf-8")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    topgrade_session._private_dir.cache_clear()
    try:
        assert topgrade_session._private_dir() == runtime
        assert not (runtime / f"uptray-askpass-{dead_pid}.sh").exists()
        assert not wrap.exists()
        assert live.is_file()
    finally:
        topgrade_session._private_dir.cache_clear()


def test_pager_among_descendants_follows_the_children_files(tmp_path: Path) -> None:
    """The kernel lists each thread's children; the walk reads those and the names."""
    proc = tmp_path / "proc"

    def process(pid: int, name: str, *children_by_thread: str) -> None:
        threads = proc / str(pid) / "task"
        threads.mkdir(parents=True)
        (proc / str(pid) / "comm").write_text(name + "\n", encoding="utf-8")
        for index, children in enumerate(children_by_thread):
            thread = threads / str(pid + index * 100)
            thread.mkdir()
            (thread / "children").write_text(children, encoding="utf-8")

    process(10, "topgrade", "11")
    process(11, "paru", "12", "13 14")  # a second thread's children count too
    process(12, "sleep")
    process(13, "sudo", "15")
    process(14, "less")
    process(15, "pacman", "10")  # a listing that points back at the root is no loop

    assert pager_among_descendants(10, proc=str(proc)) == "less"
    (proc / "14" / "comm").write_text("bat\n", encoding="utf-8")
    assert pager_among_descendants(10, proc=str(proc)) == "bat"
    # An editor is not claimed to take q; nothing is said about it.
    (proc / "14" / "comm").write_text("vim\n", encoding="utf-8")
    assert pager_among_descendants(10, proc=str(proc)) is None
    assert pager_among_descendants(99, proc=str(proc)) is None  # the run is over


def test_a_page_viewer_is_announced_and_its_closing_reported(tmp_path: Path) -> None:
    """The real less on the real terminal, closed the way the button closes it."""
    if shutil.which("less") is None:
        pytest.skip("less is not installed")
    script = tmp_path / "paging.sh"
    script.write_text(
        "#!/bin/sh\n"
        "seq 1 200 | less\n"
        "printf 'AFTER-PAGER\\n'\n",
        encoding="utf-8",
    )
    events: list[object] = []
    session = TopgradeSession(
        ["/bin/sh", str(script)],
        runs_dir=tmp_path / "runs",
        enable_askpass=False,
        env={"TERM": "xterm-256color"},
        on_event=events.append,
    )
    session.start()
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not any(
            isinstance(event, PagerOpened) for event in events
        ):
            time.sleep(0.05)

        assert [e.program for e in events if isinstance(e, PagerOpened)] == ["less"]

        session.write("q")

        session.wait(timeout=15)
    finally:
        session.close()

    kinds = [
        type(event)
        for event in events
        if isinstance(event, (PagerOpened, PagerClosed, SessionFinished))
    ]
    assert kinds == [PagerOpened, PagerClosed, SessionFinished]
    assert "AFTER-PAGER" in "".join(e.text for e in events if isinstance(e, OutputChunk))


def test_a_viewer_that_exits_at_once_is_never_announced(tmp_path: Path) -> None:
    """One look at a process named like a pager is not a document to read."""
    brief = tmp_path / "less"  # named like a pager, gone before a second look
    brief.symlink_to(shutil.which("true") or "/bin/true")
    script = tmp_path / "brief.sh"
    script.write_text(f"#!/bin/sh\n{brief}\n", encoding="utf-8")
    events: list[object] = []
    session = TopgradeSession(
        ["/bin/sh", str(script)],
        runs_dir=tmp_path / "runs",
        enable_askpass=False,
        on_event=events.append,
    )
    session.start()
    session.wait(timeout=10)
    session.close()

    assert not [event for event in events if isinstance(event, (PagerOpened, PagerClosed))]


def test_topgrade_saying_it_could_not_read_its_settings_is_an_event() -> None:
    """Topgrade 18 prints this and then runs on its defaults. It was one terminal line."""
    state = _ParserState()
    events = parse_topgrade_chunk(
        state,
        "\x1b[31mERROR\x1b[0m Failed to deserialize /home/me/.config/topgrade.toml:"
        " TOML parse error at line 16, column 1\n"
        "   |\n"
        "16 | no_self_update = true\n"
        "   | ^^^^^^^^^^^^\n"
        "unknown field `no_self_update`, expected one of `allow_root`, `pre_sudo`\n"
        "\n── 12:29:27 - System update ──────────\n",
    )

    assert [event for event in events if isinstance(event, SettingsIgnored)] == [
        SettingsIgnored(
            path="/home/me/.config/topgrade.toml", reason="TOML parse error at line 16, column 1"
        )
    ]
    # The run goes on after it, and so does the parsing of the run.
    assert any(
        isinstance(event, StepEvent) and event.name == "System update" for event in events
    )
    # Said once per file: a transcript read again does not repeat it.
    again = parse_topgrade_chunk(
        state,
        "ERROR Failed to deserialize /home/me/.config/topgrade.toml:"
        " TOML parse error at line 16, column 1\n",
    )
    assert not [event for event in again if isinstance(event, SettingsIgnored)]


def test_other_errors_are_not_mistaken_for_a_settings_file() -> None:
    events = parse_topgrade_chunk(
        _ParserState(),
        "ERROR Failed to deserialize the server's response\n"
        "ERROR /etc/pacman.conf: something else\n"
        "error: failed to init transaction (unable to lock database)\n",
    )

    assert not [event for event in events if isinstance(event, SettingsIgnored)]



def test_idle_probe_names_the_real_step_before_its_heading() -> None:
    state = _ParserState()
    parse_topgrade_chunk(state, "―― Cargo ――\r\nOverall updated 0 packages.\r\n")
    # A real Topgrade 18 probe can hang before it prints any visible text.
    hint = (
        "\x1b]7501;state=working:progress=37:msg="
        "UnVubmluZyBzdGVwIEFudGlncmF2aXR5IGV4dGVuc2lvbnM=:app=topgrade\x1b\\"
    )
    parse_topgrade_chunk(state, hint[:42])
    assert not parse_idle(state)
    parse_topgrade_chunk(state, hint[42:])
    assert parse_idle(state) == [
        StepEvent("Cargo", "ended"), StepEvent("Antigravity extensions", "running")
    ]
    assert not parse_idle(state)
    events = parse_topgrade_chunk(state, "Antigravity extensions failed:\r\n")
    assert any(isinstance(e, StepEvent) and e.status == "failed" for e in events)


def test_idle_ignores_invalid_or_superseded_progress() -> None:
    state = _ParserState()
    for value in ("abc", "/w==", "UnVubmluZyBzdGVwIAo="):
        parse_topgrade_chunk(
            state, f"\x1b]7501;state=working:progress=7:msg={value}:app=topgrade\a"
        )
        assert not parse_idle(state)
    parse_topgrade_chunk(
        state,
        "\x1b]7501;state=working:progress=37:msg=UnVubmluZyBzdGVwIGNhcmdv:app=topgrade\a"
        "\r\n―― Firmware ――\r\n",
    )
    assert not parse_idle(state)
    assert list(state.steps) == ["Firmware"]


def test_interrupt_rechecks_direct_version_child_and_only_signals_its_pidfd(
    tmp_path, monkeypatch,
) -> None:
    import signal

    session = TopgradeSession(["topgrade"], runs_dir=tmp_path)
    monkeypatch.setattr(TopgradeSession, "running", property(lambda _: True))
    monkeypatch.setattr(session, "_pid", 100)
    tasks = tmp_path / "100/task/100"
    tasks.mkdir(parents=True)
    children = tasks / "children"
    children.write_text("200 ")
    child = tmp_path / "200"
    child.mkdir()
    (child / "exe").symlink_to("/opt/antigravity/antigravity")
    args = child / "cmdline"
    args.write_bytes(b"/usr/local/bin/antigravity\0--version\0")
    monkeypatch.setattr(topgrade_session, "Path", lambda p: tmp_path / p.removeprefix("/proc/"))
    monkeypatch.setattr(os, "getsid", lambda _: 100)
    monkeypatch.setattr(os, "pidfd_open", lambda _: os.open(os.devnull, os.O_RDONLY), raising=False)
    sent = []
    monkeypatch.setattr(
        signal, "pidfd_send_signal", lambda fd, sig: sent.append((os.fstat(fd), sig)), raising=False
    )
    assert session.version_probe() == 200
    assert session.version_probe(interrupt_pid=201) is None
    children.write_text("200 201 ")
    assert session.version_probe(interrupt_pid=200) is None
    children.write_text("200 ")
    args.write_bytes(b"/usr/local/bin/antigravity\0--update-extensions\0")
    assert session.version_probe(interrupt_pid=200) is None
    assert not sent
    args.write_bytes(b"/usr/local/bin/antigravity\0--version\0")
    assert session.version_probe(interrupt_pid=200) == 200
    assert [sig for _, sig in sent] == [signal.SIGINT]


def test_summary_prefers_exact_headings_and_preserves_summary_only_steps() -> None:
    state = _ParserState()
    parse_topgrade_chunk(
        state,
        "── Firmware upgrades ──\n── Firmware ──\n── Summary ──\nFirmware: OK\nnpm: FAILED\n",
    )
    assert state.steps == {"Firmware upgrades": "ended", "Firmware": "succeeded", "npm": "failed"}


def test_progress_heading_and_summary_share_one_step() -> None:
    state = _ParserState()
    parse_topgrade_chunk(
        state, "\x1b]7501;state=working:progress=37:msg=UnVubmluZyBzdGVwIGNhcmdv:app=topgrade\a",
    )
    assert parse_idle(state) == [StepEvent("Cargo", "running")]
    parse_topgrade_chunk(state, "\r\n── Cargo ──\n── Summary ──\ncargo: OK\n")
    assert state.steps == {"Cargo": "succeeded"}
