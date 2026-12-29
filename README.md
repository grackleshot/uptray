# Uptray

> A system tray update notifier for Arch-based Linux, powered by
> [topgrade](https://github.com/topgrade-rs/topgrade).

Uptray is an independent project and is not affiliated with topgrade; it
watches pacman, AUR, Flatpak and firmware for updates and runs your
existing topgrade setup when you choose to update.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![mypy](https://img.shields.io/badge/mypy-checked-blue.svg)](https://mypy.readthedocs.io/)
[![ruff](https://img.shields.io/badge/lint-ruff-orange.svg)](https://docs.astral.sh/ruff/)

> **Status: beta.** Developed and tested on CachyOS with KDE Plasma (Wayland).
> Other Arch-based distros should work; GNOME needs the AppIndicator extension
> for the tray icon. Bug reports are welcome; see [SECURITY.md](SECURITY.md) for
> security issues.

## Features

- **System tray applet** with periodic update checking. The update count is the icon itself, large enough to read, and it stays put while a check or a preview runs; only an update in progress replaces it with the clock
- **Multi-source checking**: pacman, AUR (paru/yay/pikaur), Flatpak version and branch, firmware, reboot state — checkers run in parallel
- **Smart notifications**: deduplication that survives restarts, quiet hours, snooze, desktop action buttons, optional sound, and critical-urgency reboot alerts
- **Arch news**: reads the [archlinux.org news feed](https://archlinux.org/feeds/news/), flags items published since you last read the news, and opens them from the tray menu
- **Event-driven checks**: re-checks shortly after the pacman database changes (someone ran an upgrade), after resume from suspend, and skips checks while offline
- **Post-update maintenance reminders**: orphan packages, unmerged `.pacnew`/`.pacsave` files, oversized package cache — surfaced once per day after an update session ends. Each finding comes with a **Copy command** button for the command that addresses it (`pacman -Rs` for orphans, `pacdiff`, `paccache -r`) and a line on what that command does; Uptray copies it for a terminal and never runs it
- **Update history** shows pacman transactions in **System log** and monitored sessions in **Runs**. New runs record their scope, exit status, duration, how long each step took, and whether you cancelled. Earlier logs with an uncertain outcome are marked **Unconfirmed**. A failed run opens at its error, and only the newest 50 runs are kept.
- **Dry-run preview**: launches `topgrade --dry-run` from the tray or dialog; when the preview succeeds, an **Update now** button starts the actual update
- **Updates dialog**: **View updates** opens it in every state — up to date, still checking, nothing to check, or with sources that failed — and it follows the next check, so **Check again** shows its result in place
- **In-app run window** shows the active step, elapsed time, and recent output in Simple view. Activity reads oldest first, like the terminal, and follows its newest line unless you scrolled up; lines that only show a percentage are left out, and output that comes in columns is set in a monospace font so the columns line up. The subtitle counts what finished ("2 completed · 1 running") and, once earlier runs of the same scope exist, estimates the time left from their medians and flags a step that runs twice its usual time. Finished steps show how long they took. A neutral **Completed** means Topgrade moved on and the result is pending. Reported results change the same row to **Succeeded**, **Failed**, or **Skipped**. Only steps still missing a result when the run ends show **Unconfirmed**. The window title names the state ("Needs your answer — Uptray"), so a window behind others can be found in the taskbar. A pending question brings the decision and its actions into view without taking the keyboard focus: a hidden window comes back behind whatever you are doing and the taskbar entry asks for attention, and the notification says why. The answer Enter would give is the marked button, a retry explains itself with the failure's reason, and a menu prompt such as pacdiff's `[v/m/s/r/o/q]` gets one button per key, named with the tool's own words. A page viewer that a command opens, such as a PKGBUILD review, is treated the same way: the window says it is open and that the update continues once it is closed, **Read in terminal** brings the document up, and **Close and continue** sends `q` for you. When Topgrade reports that it could not read its settings file, the run window keeps that warning in view: Topgrade goes on with its default settings. Switch to Verbose to use the same live terminal.
- **KDE task manager progress**: when the current update operation reports a percentage, the run window and the `uptray.desktop` task icon show it live. The overlay clears between operations with unknown progress and when the run ends; it is not an overall topgrade completion estimate. Plasma must have task progress indicators enabled.
- **Quiet updates** get a time hint after two minutes. After five minutes without new text or a step change, Uptray brings the window back and offers to show the terminal or remind you in 2, 5, or 10 minutes. Spinner animations and terminal controls still render in Verbose but leave the timer and reminders alone. New text, including progress percentages, clears the alert. Passwords, questions, and page viewers keep their own controls.
- **Skipping a step** is available when Topgrade asks to retry. If Uptray can verify a stalled `antigravity --version` child on Linux, **Interrupt version check** lets you interrupt only that check after confirmation. Choose **Skip step** at the retry prompt to continue. Topgrade may report a failed step. Silence alone never interrupts an installation.
- **Exclude from future runs** is available for recognized optional steps. Confirming adds a separate `[misc]` disable entry in `$XDG_CONFIG_HOME/topgrade.d/uptray-disable-<step>.toml` (normally under `~/.config`). This also applies outside Uptray. The current run continues and the original config stays intact. Remove that file to undo the exclusion.
- **Resizable verbose output**: the terminal reports its actual size to update commands; the plain-text fallback keeps long lines horizontally scrollable and handles in-place progress redraws. Verbose shows rustup’s fixed-width progress redraws as one line per component status change. The saved transcript keeps the original output. The step sidebar can be narrowed or collapsed to give output more room.
- **Background runs** continue when you close the window. Choose **Open current run** in the tray to return to it. The tray shows when a run needs an answer and verifies the available updates after the run ends.
- **Source-specific updates** are available from the button below the package list or a source’s context menu. Select a source or package to see the action. Pacman and AUR share the system step. The action passes `--only STEP` to Topgrade, which also honors steps in your configured `misc.only` list.
- **Topgrade integration**: respects your `topgrade.toml` (including `misc.disable`, `misc.only`, and `topgrade.d/` drop-ins), launches in your preferred terminal
- **Package navigation**: double-click a package in the updates dialog to open its upstream page. The tray menu keeps the same rows in the same places whatever the check found; while a snooze is on, its Snooze row becomes **Cancel snooze**
- **Settings dialog**: three pages — **Checking**, **Running**, **Tray & alerts** — hold the interval (in minutes), sources including firmware and reboot, run mode, terminal priority, the tray's left-click action, snooze duration, icon style, notifications, quiet hours, and the autostart toggle, without touching TOML and without scrolling. Each setting explains itself right under its field; **Save** stays disabled while the quiet hours are invalid, and Restore Defaults resets the form
- **One colour language** for the tray and the windows, taken from the desktop's light or dark theme: blue is work in progress or the update count, green is up to date, amber means a restart is required, red means a check failed, and each glyph meets a 4.5:1 contrast with its disc
- **Colorblind-safe icon palette** (`tray.icon_style = "colorblind"`) plus a dedicated reboot-required icon
- **Single instance**: a second tray launch exits instead of duplicating notifications
- **Plugin architecture**: add custom checkers via entry points
- **Configurable**: TOML config at `~/.config/uptray/config.toml`
- **CLI**: `uptray --check`, `--list`, `--tray`, `--verbose`, `--json`, `--version`
- **systemd timer option**: run headless checks at boot and every 6 hours without the tray

## Requirements

The pacman checker uses `checkupdates`, which ships in the `pacman-contrib`
package. Without it the pacman source reports an error ("install
pacman-contrib") instead of silently showing zero updates.

```bash
sudo pacman -S pacman-contrib
```

## Installation

> **Coming from topgrade-update?** That was this app's old name. The
> installer removes the old install, and on first launch Uptray moves your
> settings, run history and autostart entry over to its new folders.

### On a CachyOS / Arch PC (recommended)

One command (works in fish and bash):

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/grackleshot/uptray/main/scripts/install.sh)"
```

The installer:

- installs whatever is missing of `git`, `uv` and `pacman-contrib` (asks for
  your sudo password only if something is missing)
- installs `topgrade` from the repos or, failing that, `topgrade-bin` from the
  AUR via `paru`/`yay`
- installs the app with `uv tool install` from `main` (Python 3.14, PySide6)
- adds the app-menu entry and icon, turns on autostart, and starts the tray

If the repo isn't readable anonymously (a private copy), the installer signs in
with the GitHub CLI and runs `gh auth setup-git` so git can fetch it; in that
case download the script with
`gh api -H "Accept: application/vnd.github.raw" repos/grackleshot/uptray/contents/scripts/install.sh > /tmp/uptray-install.sh`
and run `bash /tmp/uptray-install.sh`.

Pass `--no-autostart` to skip autostart. Re-running the script is safe. If your
shell can't find `uptray` afterwards, run `uv tool update-shell` once.

Update to the latest `main`:

```bash
uv tool upgrade uptray
```

Uninstall:

```bash
uptray --tray --disable
uv tool uninstall uptray
rm ~/.local/share/applications/uptray.desktop \
   ~/.local/share/icons/hicolor/scalable/apps/uptray.svg
```

### Using Uptray instead of Cachy-Update (CachyOS)

CachyOS ships its own update notifier, Cachy-Update (a fork of Arch-Update). It
runs its own tray icon plus a background check timer, so alongside Uptray you
would get two update icons and two sets of notifications. To switch it off for
your user while keeping the package installed (works in fish and bash):

```bash
# Stop its tray icon now
pkill -f arch-update-tray
# Don't start it at login (per-user override of /etc/xdg/autostart/arch-update-tray.desktop)
mkdir -p ~/.config/autostart
printf '[Desktop Entry]\nHidden=true\n' > ~/.config/autostart/arch-update-tray.desktop
# Stop its background update checks
systemctl --user disable --now arch-update.timer
```

To turn Cachy-Update back on:

```bash
rm ~/.config/autostart/arch-update-tray.desktop
systemctl --user enable --now arch-update.timer
setsid -f arch-update --tray
```

Or remove it completely (this also removes the `cachy-update` / `arch-update`
commands):

```bash
sudo pacman -Rns cachy-update
```

### From source

```bash
git clone https://github.com/grackleshot/uptray.git
cd uptray
pip install -e '.[gui]'
```

### Desktop integration

```bash
./scripts/install-desktop-integration.sh
uptray --tray --enable   # autostart at login
```

### Headless checks with a systemd user timer

Install a timer that runs `uptray --check` at boot and every 6 hours
(useful when the tray is not running, e.g. on a minimal WM setup):

```bash
./scripts/install-desktop-integration.sh --systemd-timer
systemctl --user list-timers uptray.timer   # verify
```

## Usage

### CLI

```bash
# Check for updates and notify
uptray --check

# List available updates
uptray --list

# List as JSON (for scripts)
uptray --list --json

# Run topgrade in the current terminal
uptray

# Launch the system tray applet
uptray --tray

# Enable/disable autostart
uptray --tray --enable
uptray --tray --disable

# Verbose output
uptray --check --verbose

# Print the version
uptray --version
```

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | success / system is up to date |
| 1 | updates are available (`--check`), or topgrade/tray/GUI is unavailable |
| 2 | errors, an incomplete check, or no package sources checked (including a reboot-only check) |
| 3 | the tray applet is already running |

`--list --json` includes `package_sources_checked` for every package source
attempted, including those with zero updates. Checker errors appear under
`sources`, and the reboot probe is reported separately from the package total.

### Keyboard shortcuts

| Key | Where | Action |
| --- | --- | --- |
| Esc | Run window | Close a finished run; while it runs, hide it to the tray. The terminal and a pending question keep the key for themselves |
| Ctrl+1 / Ctrl+2 | Run window | Switch to Simple / Verbose view |
| Ctrl+F | Updates dialog | Focus the package filter |
| Ctrl+F | Run logs | Find in the log; Enter jumps to the next match |

Tab moves through every control, and the one holding keyboard focus always shows
a 2px accent ring: buttons, fields, tabs, lists, checkboxes and the run window's
steps and activity views.

### Configuration

Create `~/.config/uptray/config.toml`:

```toml
# Check interval in seconds (default: 3600; allowed range: 300–86400)
check_interval = 3600

# Terminal emulator priority (first available wins)
terminals = ["konsole", "alacritty", "kitty", "xterm"]

# Per-source enable/disable
[sources.pacman]
enabled = true

[sources.aur]
enabled = true

[sources.flatpak]
enabled = true

[sources.firmware]
enabled = true

# Notification settings
[notifications]
enabled = true
quiet_hours_start = 23  # 11 PM
quiet_hours_end = 7     # exclusive: quiet until 7 AM
sound = false           # request the notification server's default sound

# Tray behavior
[tray]
click_action = "show_updates"  # "show_updates" or "run_topgrade" ("default" is an older name for "show_updates")
snooze_hours = 4
icon_style = "default"        # "default" or "colorblind"
```

Snooze state and notification deduplication persist across restarts in
`~/.local/state/uptray/state.json`, so restarting the tray does not
re-notify about updates you already saw.

Configuration precedence is **CLI arguments → environment variables → TOML file → defaults**.
Overrides apply to `--check`, `--list`, and `--tray`:

| Setting | Environment variable | CLI override |
| --- | --- | --- |
| Check interval | `UPTRAY_CHECK_INTERVAL` | `--check-interval SECONDS` |
| Terminal priority | `UPTRAY_TERMINALS` (colon-separated) | Repeat `--terminal COMMAND` |
| Checker enablement | `UPTRAY_SOURCE_<NAME>_ENABLED` | `--enable-source NAME` / `--disable-source NAME` |
| Notifications | `UPTRAY_NOTIFICATIONS_ENABLED` | `--enable-notifications` / `--disable-notifications` |
| Quiet hours | `UPTRAY_QUIET_HOURS_START`, `UPTRAY_QUIET_HOURS_END` | `--quiet-hours-start HOUR`, `--quiet-hours-end HOUR`, or `--no-quiet-hours` |
| Notification sound | `UPTRAY_NOTIFICATIONS_SOUND` | `--sound` / `--no-sound` |
| Tray click action | `UPTRAY_TRAY_CLICK_ACTION` | `--tray-click-action ACTION` |
| Snooze duration | `UPTRAY_TRAY_SNOOZE_HOURS` | `--snooze-hours HOURS` |
| Icon style | `UPTRAY_TRAY_ICON_STYLE` | `--icon-style default\|colorblind` |

Boolean environment values accept `true`/`false`, `yes`/`no`, `on`/`off`, or `1`/`0`.
For checker names, use uppercase letters and preserve underscores; for example,
`UPTRAY_SOURCE_CUSTOM_MY_CHECK_ENABLED` controls the `custom_my_check` checker.

### Plugin architecture

Create a Python package with a custom checker:

```python
from uptray.core.provider import UpdateChecker
from uptray.core.models import Update

class MyChecker(UpdateChecker):
    name = "my-checker"
    label = "My Checker"

    def is_available(self) -> bool:
        return True  # or check for required tools

    def check(self) -> list[Update]:
        # Return list of Update objects
        return [Update(name="pkg", old_version="1.0", new_version="2.0", source="my-checker")]
```

Register via `pyproject.toml`:

```toml
[project.entry-points."uptray.plugins"]
my-checker = "mypackage.plugins:MyChecker"
```

For a simple command-based checker, add a command that prints lines in
`name old-version -> new-version` format:

```toml
[[sources.custom_commands]]
name = "my-checker"
command = ["my-update-check", "--list"]
enabled = true
```

## Architecture

```
uptray/
├── src/uptray/
│   ├── cli/
│   │   └── main.py          # CLI entry point & argument parsing
│   ├── core/
│   │   ├── checkers/
│   │   │   ├── builtins.py   # Pacman, AUR, Flatpak, Firmware checkers
│   │   │   ├── facade.py     # UpdateEngine facade (check_all, find_terminal)
│   │   │   ├── reboot.py     # Reboot-required detection
│   │   │   └── __init__.py   # Public API re-exports
│   │   ├── logging/          # Rotating file + optional console logging
│   │   ├── arch_news.py      # Arch news feed reader + read markers
│   │   ├── autostart.py      # XDG autostart management
│   │   ├── config.py         # TOML config loader/saver
│   │   ├── engine.py         # UpdateEngine (parallel plugin orchestration)
│   │   ├── history.py        # pacman.log upgrade-session parser
│   │   ├── links.py          # Upstream package URL resolution
│   │   ├── maintenance.py    # Orphans / pacnew / cache detection
│   │   ├── models.py         # Update, CheckResult, Config dataclasses
│   │   ├── network.py        # NetworkManager connectivity probe
│   │   ├── notification_engine.py  # Dedup + quiet hours + deferral
│   │   ├── notifications.py  # DBus/jeepney + notify-send client
│   │   ├── quiet_hours.py    # Time window helpers
│   │   ├── state.py          # Persistent snooze/dedup state (XDG_STATE_HOME)
│   │   ├── subprocess.py     # Process-group timeout runner
│   │   └── topgrade_config.py # topgrade.toml/topgrade.d parser
│   └── gui/
│       ├── tray.py           # System tray applet (PySide6)
│       ├── tray_logic.py     # Pure Python tray helpers (testable)
│       ├── dialog.py         # Updates, history, maintenance dialogs
│       ├── settings.py       # Settings dialog
│       └── icons.py          # Programmatic icon generation
├── tests/                    # pytest test suite
├── icons/                    # SVG icon assets
├── scripts/                  # Helper scripts
└── pyproject.toml
```

## Quality

```bash
# Linting
ruff check src/ tests/

# Type checking
mypy src/

# Testing
pytest tests/

# All checks
ruff check src/ tests/ && mypy src/ && pytest tests/
```

## Privacy

- No telemetry. Network traffic comes from the update tools themselves
  (`checkupdates`, your AUR helper, `flatpak`, `fwupdmgr`, `topgrade`) plus the
  Arch news feed (`https://archlinux.org/feeds/news/`).
- Run transcripts are kept in `~/.local/share/uptray/runs/`. They can
  contain package names and your hostname; sudo passwords are never written.
- **Diagnose** (offered after a failed run) starts an AI coding agent you have
  installed (`claude`, `codex` or `pi`) and points it at the failed run's
  transcript. That agent sends what it reads to its provider. Nothing is sent
  unless you open Diagnose and start an agent.

## Releasing

1. Bump `__version__` in `src/uptray/__init__.py` and commit.
2. Tag and push: `git tag v0.9.1 && git push origin v0.9.1`.

The release workflow then creates the GitHub release (wheel and source
archive) and builds, tests and publishes the `uptray` AUR package from
`packaging/aur/PKGBUILD`.

One-time AUR setup for the maintainer: create an account on
[aur.archlinux.org](https://aur.archlinux.org), make a key used only for this
(`ssh-keygen -t ed25519 -f ~/.ssh/aur-uptray -C uptray-aur`), paste
`~/.ssh/aur-uptray.pub` into **My Account → SSH Public Key**, and store the
private key as a repository secret:
`gh secret set AUR_SSH_PRIVATE_KEY -R grackleshot/uptray < ~/.ssh/aur-uptray`.
Without the secret the workflow still builds and tests the package but skips
publishing.

## Contributing

1. Fork the repository
2. Create a feature branch
3. Write tests for new functionality
4. Ensure `ruff check`, `mypy`, and `pytest` all pass
5. Submit a pull request

## License

MIT
