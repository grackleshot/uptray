"""Tests for programmatic icon generation."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor, QPalette  # noqa: E402

from uptray.gui.icons import IconCache, contrast, status_pixmap  # noqa: E402
from uptray.gui.style import colors  # noqa: E402


def test_default_and_colorblind_styles_are_selectable(qapp) -> None:  # noqa: ANN001
    default_cache = IconCache()
    colorblind_cache = IconCache("colorblind")

    assert default_cache.style == "default"
    assert colorblind_cache.style == "colorblind"
    # Unknown styles fall back to the default palette.
    assert IconCache("bogus").style == "default"


def test_reboot_icon_is_cached_and_distinct(qapp) -> None:  # noqa: ANN001
    cache = IconCache()

    first = cache.reboot()
    second = cache.reboot()
    updates = cache.updates(3)

    assert first is second  # cached
    assert not first.isNull()
    assert updates.cacheKey() != first.cacheKey()


def test_error_icon_is_distinct_in_both_styles(qapp) -> None:  # noqa: ANN001
    for style in ("default", "colorblind"):
        cache = IconCache(style)
        err = cache.error().pixmap(64, 64).toImage().cacheKey()
        assert err != cache.idle().pixmap(64, 64).toImage().cacheKey()
        assert err != cache.uptodate().pixmap(64, 64).toImage().cacheKey()


def test_update_count_is_the_icon_itself_in_every_size(qapp) -> None:  # noqa: ANN001
    """The count replaced the unreadable corner badge, and fits the disc at every size."""
    from PySide6.QtCore import QSize

    cache = IconCache()
    seven, thirteen, many = cache.updates(7), cache.updates(13), cache.updates(107)

    assert seven.cacheKey() != thirteen.cacheKey()
    assert many.cacheKey() == cache.updates(250).cacheKey()  # capped at 99+
    for icon in (seven, thirteen, many):
        assert {QSize(s, s) for s in (16, 22, 64)} <= set(icon.availableSizes())
        for size in (16, 22, 64):
            image = icon.pixmap(size, size).toImage()
            # In the outermost column, half-way down, only the disc's own blue may
            # show: a white numeral would mean it spills over the edge.
            for x in (0, size - 1):
                assert image.pixelColor(x, size // 2).red() < 128


@contextmanager
def _theme(qapp, dark: bool) -> Iterator[None]:  # noqa: ANN001
    """Switch the palette to a light or a dark desktop, and restore it afterwards."""
    original = qapp.palette()
    palette = QPalette(original)
    palette.setColor(QPalette.ColorRole.Window, QColor("#31363b" if dark else "#eff0f1"))
    qapp.setPalette(palette)
    try:
        yield
    finally:
        qapp.setPalette(original)


def _disc(icon) -> QColor:  # noqa: ANN001
    """The fill colour of a disc icon, sampled well inside its edge."""
    return QColor(icon.pixmap(64, 64).toImage().pixelColor(8, 32))


def _strongest_mark(icon, disc: QColor, size: int) -> float:  # noqa: ANN001
    """Contrast between the disc and the pixel that stands out most against it."""
    image = icon.pixmap(size, size).toImage()
    return max(
        contrast(QColor(image.pixelColor(x, y)), disc) for x in range(size) for y in range(size)
    )


def test_tray_discs_are_the_theme_tokens(qapp) -> None:  # noqa: ANN001
    """Tray and windows share one colour language, and it follows the desktop theme."""
    roles = {
        "idle": "muted",
        "checking": "accent",
        "uptodate": "success",
        "reboot": "warning",
        "error": "danger",
    }
    cache = IconCache()
    for dark in (False, True):
        with _theme(qapp, dark):
            tokens = colors()
            for state, token in roles.items():
                assert _disc(getattr(cache, state)()) == QColor(tokens[token]), (dark, state)
            assert _disc(cache.updates(2)) == QColor(tokens["accent"]), dark


def test_every_mark_stands_out_from_its_disc(qapp) -> None:  # noqa: ANN001
    """White on the old up-to-date disc measured 2.36:1, under the 3:1 minimum."""
    for dark in (False, True):
        with _theme(qapp, dark):
            for style in ("default", "colorblind"):
                cache = IconCache(style)
                icons = [cache.checking(), cache.uptodate(), cache.reboot(), cache.error()]
                icons += [cache.updates(1), cache.updates(12), cache.updates(120)]
                for icon in icons:
                    disc = _disc(icon)
                    for size in (16, 22, 64):
                        assert _strongest_mark(icon, disc, size) >= 4.5, (dark, style, size)


def test_status_icons_stand_out_from_their_disc(qapp) -> None:  # noqa: ANN001
    for dark in (False, True):
        with _theme(qapp, dark):
            for kind in (
                "pending",
                "running",
                "completed",
                "done",
                "failed",
                "skipped",
                "unconfirmed",
                "warning",
            ):
                icon = status_pixmap(kind, 16)
                image = icon.toImage()
                disc = QColor(image.pixelColor(2, 8))
                strongest = max(
                    contrast(QColor(image.pixelColor(x, y)), disc)
                    for x in range(16)
                    for y in range(16)
                )
                assert strongest >= 3.0, (dark, kind)


def test_icon_cache_follows_a_theme_switch(qapp) -> None:  # noqa: ANN001
    cache = IconCache()
    with _theme(qapp, False):
        light = cache.uptodate().pixmap(64, 64).toImage()
    with _theme(qapp, True):
        dark = cache.uptodate().pixmap(64, 64).toImage()

    assert light != dark
    with _theme(qapp, False):
        assert cache.uptodate().pixmap(64, 64).toImage() == light


def test_unconfirmed_is_not_drawn_like_skipped(qapp) -> None:  # noqa: ANN001
    """A step with no outcome is not a step that was left out."""
    unconfirmed = status_pixmap("unconfirmed", 16).toImage()
    assert unconfirmed != status_pixmap("skipped", 16).toImage()
    assert unconfirmed != status_pixmap("pending", 16).toImage()
