"""Tests for the shared text helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from uptray.core.text import count, listing, time_ago

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(("n", "expected"), [(0, "0 updates"), (1, "1 update"), (2, "2 updates")])
def test_count_pluralises(n: int, expected: str) -> None:
    assert count(n, "update") == expected


def test_count_accepts_an_irregular_plural() -> None:
    assert count(1, "source", "sources") == "1 source"
    assert count(4, "source", "sources") == "4 sources"


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], ""),
        (["pacman"], "pacman"),
        (["pacman", "AUR"], "pacman and AUR"),
        (["pacman", "AUR", "Flatpak"], "pacman, AUR and Flatpak"),
    ],
)
def test_listing_reads_like_a_sentence(names: list[str], expected: str) -> None:
    assert listing(names) == expected


def test_listing_accepts_any_iterable() -> None:
    assert listing(name.upper() for name in ["a", "b"]) == "A and B"


@pytest.mark.parametrize(
    ("ago", "expected"),
    [
        (timedelta(seconds=0), "just now"),
        (timedelta(seconds=59), "just now"),
        (timedelta(seconds=60), "1 min ago"),
        (timedelta(minutes=4, seconds=9), "4 min ago"),
        (timedelta(minutes=59, seconds=59), "59 min ago"),
        (timedelta(hours=1), "1 h ago"),
        (timedelta(hours=23, minutes=59), "23 h ago"),
        (timedelta(hours=24), "2026-12-15 12:00"),
        (timedelta(seconds=-30), "just now"),  # a clock that is slightly ahead
    ],
)
def test_time_ago_bucket(ago: timedelta, expected: str) -> None:
    assert time_ago(NOW - ago, NOW) == expected


def test_time_ago_defaults_to_now_and_accepts_naive_datetimes() -> None:
    naive = datetime(2026, 12, 16, 12, 0)

    assert time_ago(naive - timedelta(minutes=3), naive) == "3 min ago"
    assert time_ago(datetime.now() - timedelta(minutes=2)).endswith("min ago")
