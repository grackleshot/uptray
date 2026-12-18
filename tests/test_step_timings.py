"""Saved step durations and same-scope samples for the run monitor."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from uptray.core.run_history import summarize_run
from uptray.core.run_metadata import (
    RunMetadata,
    metadata_path,
    read_metadata,
    recent_step_medians,
    save_metadata,
)
from uptray.core.topgrade_session import StepEvent, TopgradeSession


def test_session_times_boundaries_and_excludes_skipped_or_retried_steps(tmp_path: Path) -> None:
    events: list[object] = []
    log = tmp_path / "example.log"
    session = TopgradeSession(
        [
            "/bin/sh", "-c",
            "echo '── Packages ──'; sleep 0.1; echo '── Firmware ──'; "
            "echo '── Flaky ──'; echo 'Flaky failed: unavailable'; "
            "echo '── Flaky ──'; echo '── Summary ──'; "
            "echo 'Packages: OK'; echo 'Firmware: SKIPPED'; echo 'Flaky: OK'",
        ],
        log_path=log, enable_askpass=False, on_event=events.append,
    )
    session.start()
    assert session.wait(5) == 0
    session.close()
    timings = summarize_run(log).step_durations
    assert set(timings) == {"Packages"}
    assert timings["Packages"] > 0
    completed = [
        event for event in events
        if isinstance(event, StepEvent) and event.name == "Packages" and event.status != "running"
    ]
    assert [event.status for event in completed] == ["ended", "succeeded"]
    assert all(event.duration_s == timings["Packages"] for event in completed)


def test_timing_samples_ignore_unusable_runs_and_read_five_recent_matches(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    base = RunMetadata(tmp_path / "test.log", "Full update", now, now, 0, False, False, ())
    for i in range(6):
        save_metadata(
            tmp_path / f"{i}.log.json",
            replace(base, step_durations={"Packages": i + 1, "Firmware": 50}),
        )
    for i, record in enumerate([
        replace(base, cancelled=True), replace(base, returncode=1),
        replace(base, failed_steps=("Packages",)), replace(base, scope="Preview"),
        replace(base, transcript_incomplete=True),
    ]):
        save_metadata(
            tmp_path / f"bad{i}.log.json", replace(record, step_durations={"Packages": 99})
        )
    assert recent_step_medians(tmp_path, "Full update") == {"Packages": 4, "Firmware": 50}
    assert recent_step_medians(tmp_path, "Update Flatpak") == {}

    for i in range(50):
        (tmp_path / f"z{i}.log.json").write_text("{}")
    assert recent_step_medians(tmp_path, "Full update") == {}


def test_read_legacy_and_invalid_timing_fields(tmp_path: Path) -> None:
    now = datetime.now(timezone.utc)
    log = tmp_path / "test.log"
    path = metadata_path(log)
    save_metadata(path, RunMetadata(log, "Preview", now, now, 0, False, False, ()))
    data = json.loads(path.read_text())
    del data["step_durations"]
    path.write_text(json.dumps(data))
    legacy = read_metadata(path)
    assert legacy is not None and legacy.step_durations == {}
    data["step_durations"] = {"valid": 2.5, "bad": -1, "bool": True, "huge": 10**400}
    path.write_text(json.dumps(data))
    record = read_metadata(path)
    assert record is not None and record.step_durations == {"valid": 2.5}
