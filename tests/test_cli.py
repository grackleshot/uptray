"""Tests for the CLI's machine-readable update output."""

from __future__ import annotations

import json

import pytest

from uptray.cli import main as cli
from uptray.cli.main import _print_json
from uptray.core.models import CheckResult, Config, CustomCommandConfig, Update


def test_json_output_includes_flatpak_branch(capsys) -> None:
    result = CheckResult(
        source="flatpak",
        updates=[Update("org.example.App", "?", "2.0", "flatpak", branch="stable")],
    )

    _print_json([result], 1)

    payload = json.loads(capsys.readouterr().out)
    assert payload["package_sources_checked"] == ["flatpak"]
    [update] = payload["sources"]["flatpak"]["updates"]
    assert update["branch"] == "stable"


def test_cli_values_override_loaded_configuration(monkeypatch) -> None:
    cfg = Config(check_interval=900)
    cfg.notifications.enabled = False
    cfg.notifications.quiet_hours_start = 22
    cfg.notifications.quiet_hours_end = 6
    cfg.sources["pacman"].enabled = False
    cfg.custom_commands = [CustomCommandConfig("My Check", ["my-checker"], enabled=False)]
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)
    monkeypatch.setattr(cli, "load_config", lambda: cfg)
    captured: list[Config] = []
    monkeypatch.setattr(
        cli,
        "cmd_list",
        lambda loaded_cfg, *, json_output=False: captured.append(loaded_cfg) or 0,
    )

    result = cli.main(
        [
            "--list",
            "--check-interval",
            "1800",
            "--terminal",
            "kitty",
            "--terminal",
            "xterm",
            "--enable-source",
            "pacman",
            "--enable-source",
            "custom_my_check",
            "--disable-source",
            "flatpak",
            "--enable-notifications",
            "--no-quiet-hours",
            "--tray-click-action",
            "run_topgrade",
            "--snooze-hours",
            "8",
        ]
    )

    assert result == 0
    assert captured == [cfg]
    assert cfg.check_interval == 1800
    assert cfg.terminals == ["kitty", "xterm"]
    assert cfg.sources["pacman"].enabled is True
    assert cfg.sources["flatpak"].enabled is False
    assert cfg.custom_commands[0].enabled is True
    assert cfg.notifications.enabled is True
    assert cfg.notifications.quiet_hours_start is None
    assert cfg.notifications.quiet_hours_end is None
    assert cfg.tray.click_action == "run_topgrade"
    assert cfg.tray.snooze_hours == 8


def test_cli_rejects_overrides_without_a_mode(monkeypatch) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--check-interval", "900"])


def test_cli_rejects_empty_terminal_name(monkeypatch) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--list", "--terminal", "   "])


def test_version_flag(capsys) -> None:
    from uptray import __version__

    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])

    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_tray_config_error_sends_notification(monkeypatch, capsys) -> None:
    def boom() -> Config:
        raise ValueError("bad toml")

    sent: list[str] = []
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)
    monkeypatch.setattr(cli, "load_config", boom)
    monkeypatch.setattr(cli, "send_message", lambda summary, body, **_kw: sent.append(body))

    assert cli.main(["--tray"]) == 2
    assert "bad toml" in sent[0]
    assert "bad toml" in capsys.readouterr().err

    sent.clear()
    assert cli.main(["--check"]) == 2
    assert sent == []


def test_cmd_check_reboot_with_a_package_checker_is_up_to_date(monkeypatch, capsys) -> None:
    results = [
        CheckResult(source="pacman", updates=[]),
        CheckResult(
            source="reboot", updates=[Update("kernel", "", "reboot required", "reboot")]
        ),
    ]
    monkeypatch.setattr(cli, "check_all", lambda _cfg: results)

    code = cli.cmd_check(Config())

    out = capsys.readouterr().out
    assert code == 0
    assert "Reboot required." in out
    assert "System is up to date." in out


@pytest.mark.parametrize("mode", ["--check", "--list", "--json"])
def test_reboot_only_reports_missing_package_coverage(monkeypatch, capsys, mode) -> None:
    reboot = CheckResult(
        source="reboot", updates=[Update("kernel", "", "reboot required", "reboot")]
    )
    monkeypatch.setattr(cli, "check_all", lambda _cfg: [reboot])

    if mode == "--check":
        code = cli.cmd_check(Config())
    else:
        code = cli.cmd_list(Config(), json_output=mode == "--json")

    out, err = capsys.readouterr()
    assert code == 2
    assert "No package sources checked." in err
    if mode == "--json":
        payload = json.loads(out)
        assert payload["total"] == 0
        assert payload["package_sources_checked"] == []
        assert payload["sources"]["reboot"]["updates"]
    else:
        assert "Reboot required." in out
        assert "up to date" not in out


def test_cli_rejects_unknown_source(monkeypatch) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)
    monkeypatch.setattr(cli, "load_config", lambda: Config())

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--list", "--enable-source", "nonexistent"])


def test_cli_names_every_unknown_source(monkeypatch, capsys) -> None:  # noqa: ANN001
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)
    monkeypatch.setattr(cli, "load_config", lambda: Config())

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--list", "--enable-source", "nope", "--disable-source", "nada"])

    assert "2 unknown sources: nada, nope" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("names", "expected"), [(["pkg"], "1 update"), (["a", "b"], "2 updates")]
)
def test_list_and_check_pluralise_the_total(monkeypatch, capsys, names, expected) -> None:  # noqa: ANN001
    updates = [Update(name, "1", "2", "pacman") for name in names]
    monkeypatch.setattr(cli, "check_all", lambda _cfg: [CheckResult("pacman", updates)])
    cfg = Config()
    cfg.notifications.enabled = False

    assert cli.cmd_list(cfg) == 0
    assert f"Total: {expected}" in capsys.readouterr().out
    assert cli.cmd_check(cfg) == 1
    assert f"{expected} available." in capsys.readouterr().out


def test_cli_rejects_conflicting_sound_flags(monkeypatch) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda **_kwargs: None)

    with pytest.raises(SystemExit, match="2"):
        cli.main(["--check", "--sound", "--no-sound"])
