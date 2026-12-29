from __future__ import annotations

from uptray.core.topgrade_config import (
    TOPGRADE_STEP_MAP,
    get_disabled_categories,
    get_disabled_steps,
    get_only_steps,
    load_topgrade_config,
    only_restricted_checkers,
)


def test_load_topgrade_config_returns_empty_dict_when_missing(tmp_path) -> None:
    assert load_topgrade_config(tmp_path / "missing.toml") == {}


def test_load_topgrade_config_reads_toml(tmp_path) -> None:
    path = tmp_path / "topgrade.toml"
    path.write_text('flatpak = false\n[linux]\ndisabled = true\n')

    assert load_topgrade_config(path) == {"flatpak": False, "linux": {"disabled": True}}


def test_load_topgrade_config_merges_topgrade_d_then_main_file(
    tmp_path, monkeypatch  # noqa: ANN001
) -> None:
    dropin = tmp_path / "topgrade.d"
    dropin.mkdir()
    (dropin / "10-extra.toml").write_text(
        '[git]\nrepos = ["a"]\n[misc]\ndisable = ["flatpak"]\n'
    )
    (dropin / "20-override.toml").write_text('[misc]\ndisable = ["firmware"]\n')
    (tmp_path / "topgrade.toml").write_text('[misc]\ndisable = ["pacman"]\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    merged = load_topgrade_config()

    assert merged["git"] == {"repos": ["a"]}
    assert merged["misc"]["disable"] == ["pacman", "firmware", "flatpak"]


def test_unparsable_dropin_is_skipped_without_dropping_other_files(
    tmp_path, monkeypatch, caplog  # noqa: ANN001
) -> None:
    dropin = tmp_path / "topgrade.d"
    dropin.mkdir()
    (dropin / "10-disable.toml").write_text('[misc]\ndisable = ["flatpak"]\n')
    (dropin / "README").write_text("Notes about these drop-ins: not TOML.\n")
    (dropin / "20-broken.toml").write_text("[misc\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

    merged = load_topgrade_config()

    assert merged["misc"]["disable"] == ["flatpak"]
    assert "README" in caplog.text
    assert "20-broken.toml" in caplog.text


def test_get_disabled_steps_returns_false_top_level_steps_lowercased() -> None:
    cfg = {"Flatpak": False, "pacman": True, "linux": {"disabled": True}}

    assert get_disabled_steps(cfg) == {"flatpak"}


def test_get_disabled_categories_returns_disabled_nested_categories_lowercased() -> None:
    cfg = {"linux": {"disabled": True}, "git": {"disabled": False}, "flatpak": False}

    assert get_disabled_categories(cfg) == {"linux"}


def test_topgrade_step_map_maps_known_steps_to_checker_names() -> None:
    assert TOPGRADE_STEP_MAP["pacman"] == {"pacman"}
    assert TOPGRADE_STEP_MAP["yay"] == {"aur"}
    assert TOPGRADE_STEP_MAP["paru"] == {"aur"}
    assert TOPGRADE_STEP_MAP["pikaur"] == {"aur"}
    assert TOPGRADE_STEP_MAP["flatpak"] == {"flatpak"}
    assert TOPGRADE_STEP_MAP["linux"] == {"pacman", "aur"}


def test_get_only_steps_returns_none_when_unrestricted() -> None:
    assert get_only_steps({}) is None
    assert get_only_steps({"misc": {"only": []}}) is None
    assert get_only_steps({"misc": {"disable": ["flatpak"]}}) is None


def test_only_steps_restrict_non_listed_checkers() -> None:
    only = get_only_steps({"misc": {"only": ["flatpak", "git"]}})

    assert only == {"flatpak", "git"}
    # git is not a uptray checker, so only flatpak survives.
    assert only_restricted_checkers(only) == {"pacman", "aur", "firmware"}



def test_future_step_exclusion_is_additive_and_reversible(tmp_path, monkeypatch) -> None:
    from uptray.core.topgrade_config import exclude_future_step

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    main = tmp_path / "topgrade.toml"
    original = '# Keep this comment\n[misc]\ndisable = ["cargo"]\n'
    main.write_text(original)
    assert exclude_future_step("Cargo") is None
    path = exclude_future_step("Antigravity extensions")
    assert path == tmp_path / "topgrade.d/uptray-disable-antigravity.toml"
    assert get_disabled_steps(load_topgrade_config()) == {"cargo", "antigravity"}
    assert exclude_future_step("Antigravity extensions") is None
    assert main.read_text() == original
    path.unlink()
    assert get_disabled_steps(load_topgrade_config()) == {"cargo"}


def test_exclusion_never_guesses_or_overwrites(tmp_path, monkeypatch) -> None:
    import pytest

    from uptray.core.topgrade_config import exclude_future_step

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "topgrade.toml").write_text("[misc]\n")
    for unknown in ("System update", "../custom", "Unrecognized"):
        with pytest.raises(ValueError):
            exclude_future_step(unknown)
    path = tmp_path / "topgrade.d/uptray-disable-rustup.toml"
    path.parent.mkdir()
    path.write_text("# User file\n")
    with pytest.raises(FileExistsError):
        exclude_future_step("rustup")
    assert path.read_text() == "# User file\n"


def test_only_step_for_step_maps_known_headings_and_rejects_others() -> None:
    from uptray.core.topgrade_config import only_step_for_step

    assert only_step_for_step("System update") == "system"
    assert only_step_for_step("  firmware   upgrades ") == "firmware"
    assert only_step_for_step("Flatpak") == "flatpak"
    assert only_step_for_step("Broken") is None
