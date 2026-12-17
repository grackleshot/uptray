"""Small text helpers shared by the CLI, notifications, tray and dialogs."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime


def count(n: int, word: str, plural: str | None = None) -> str:
    """Return "1 update" or "3 updates" where code used to print "3 update(s)"."""
    if n == 1:
        return f"{n} {word}"
    return f"{n} {plural or word + 's'}"


def listing(names: Iterable[str]) -> str:
    """Join names the way a sentence does: "pacman", "pacman and AUR", "a, b and c"."""
    names = list(names)
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def time_ago(when: datetime, now: datetime | None = None) -> str:
    """Describe a past moment relative to *now*.

    "just now" under a minute, then "4 min ago" and "3 h ago". Anything older
    than a day is given as a date: "31 h ago" no longer says which day it was.
    """
    reference = now or datetime.now(when.tzinfo)
    seconds = (reference - when).total_seconds()
    if seconds < 60:
        return "just now"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} h ago"
    return when.strftime("%Y-%m-%d %H:%M")
