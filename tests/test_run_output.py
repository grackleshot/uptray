"""Replay terminal output without running an updater."""

import pytest

from uptray.gui.run_output import OutputActivity, RunOutput


def _component(name: str, status: str) -> str:
    row = f"{name:>13} {status}".ljust(80)
    return f"\x1b[1m{row[:13]}\x1b[0m{row[13:]}"


@pytest.mark.parametrize("size", [1, 5, 30, 4096])
def test_rustup_progress_does_not_overwrite_cargo(size: int) -> None:
    bars = _component("rustc", "downloading [###]") + _component("rustfmt", "installed")
    done = _component("rustc", "installed") + _component("rustfmt", "installed")
    data = f"rustup\r\n\r{bars}\x1b[1A\r{bars}\x1b[1A\r{done}\r\nCargo\r\n"
    output = RunOutput()
    actual = "".join(output.feed(data[i:i+size]) for i in range(0, len(data), size))
    assert actual + output.flush() == (
        "rustup\r\nrustc downloading\r\nrustfmt installed\r\nrustc installed\r\n\r\nCargo\r\n"
    )


def test_normal_terminal_bytes_and_incomplete_prompt_survive() -> None:
    data = "A\rB\n\x1b[2A\r\x1b[1mPassword: \x1b[0m"
    output = RunOutput()
    assert "".join(output.feed(c) for c in data) + output.flush() == data
    data = "\r\x1b[1m" + "x" * 8192
    assert output.feed(data) == data
    assert not output.pending


@pytest.mark.parametrize("size", [1, 2, 7, 4096])
def test_spinner_and_control_sequences_are_idle_across_reads(size: int) -> None:
    data = "".join(f"\x1b[1G\x1b[0K{frame}" for frame in "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏-\\|/")
    data += "\r\n\t\b \x1b[?25l\x1b[2K\x1b[0m\x1b[?25h\x1b(B"
    data += "\x1b]0;Topgrade - npm\a\x1b]7501;state=working:progress=35:app=topgrade\x1b\\"
    data += "\x9b1G\x9d0;title\x9c"
    activity = OutputActivity()
    for i in range(0, len(data), size):
        assert not activity.feed(data[i:i + size])
    assert activity.feed("next line")


def test_real_text_between_redraws_counts_even_without_a_newline() -> None:
    activity = OutputActivity()
    assert activity.feed("⠋\x1b[1G\x1b[0K\x1b[33mnpm warn\x1b[")
    assert not activity.feed("0m\r⠙")
    assert activity.feed("\r42%")
    assert activity.feed("⠹\x1b]0;title\x1b\\更新中⠸")
    assert activity.feed("?")


def test_unfinished_control_string_recovers_at_line_boundary() -> None:
    activity = OutputActivity()
    assert not activity.feed("\x1b]0;" + "x" * 16384)
    assert activity.feed("\r\nInstalling")
