"""Tests for the Diagnose drawer's agent session."""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from uptray.core.models import Config  # noqa: E402
from uptray.gui import diagnose_panel as panel_mod  # noqa: E402


class _RecordingSession:
    """Stands in for the PTY session and remembers how it was asked to run."""

    def __init__(self, command: list[str], **kwargs: object) -> None:
        self.command = command
        self.kwargs = kwargs
        self.started = False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_the_agent_runs_with_its_output_left_unparsed(qapp, qtbot, tmp_path, monkeypatch) -> None:  # noqa: ANN001
    """An agent's terminal is not a topgrade transcript. Read for prompts, a screen
    that never ends a line grew until the parser held the GIL for minutes.
    """
    monkeypatch.setattr(panel_mod, "available_agents", lambda: ["codex"])
    made: list[_RecordingSession] = []

    def make(command: list[str], **kwargs: object) -> _RecordingSession:
        made.append(_RecordingSession(command, **kwargs))
        return made[-1]

    monkeypatch.setattr(panel_mod, "TopgradeSession", make)
    panel = panel_mod.DiagnosePanel(Config(), tmp_path / "runs", lambda: "diagnose this run")
    qtbot.addWidget(panel)

    panel._start_agent()

    assert len(made) == 1
    assert made[0].started
    assert made[0].command[0] == "codex"
    assert made[0].kwargs["parse_output"] is False
    assert made[0].kwargs["enable_askpass"] is False
    panel._end_agent()
