"""Tests for programmatic icon generation."""

from __future__ import annotations

from uptray.gui.icons import IconCache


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
