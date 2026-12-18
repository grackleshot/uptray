"""Use the terminal protocol from rustup without running an updater."""

import pytest

from uptray.gui.run_output import RunOutput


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
