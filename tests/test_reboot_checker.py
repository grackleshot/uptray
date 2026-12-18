"""Tests for reboot-required detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from uptray.core.checkers.reboot import RebootRequiredChecker


def test_reboot_checker_no_reboot_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """No reboot required when the machine carries no marker and pacman is absent.

    Both have to be forced: the checker reads the real /run/reboot-required, and
    a CI runner that carries one (Ubuntu images sometimes do) failed this test.
    """

    def mock_open(path: str, *args: object, **kwargs: object) -> object:
        raise FileNotFoundError(path)

    monkeypatch.setattr("builtins.open", mock_open)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert RebootRequiredChecker().check() == []


def test_reboot_checker_debian_style(tmp_path: Path, monkeypatch: object) -> None:
    """Detect reboot required via /run/reboot-required."""
    reboot_file = tmp_path / "reboot-required"
    reboot_file.write_text("Some reason\n")

    def mock_open(path: str, *args: object, **kwargs: object) -> object:
        if path == "/run/reboot-required":
            return reboot_file.open(*args, **kwargs)
        raise FileNotFoundError(path)

    monkeypatch.setattr("builtins.open", mock_open)
    checker = RebootRequiredChecker()
    result = checker.check()
    assert len(result) == 1
    assert result[0].source == "reboot"
    assert "reboot required" in result[0].new_version
