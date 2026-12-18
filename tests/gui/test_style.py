"""Tests for the shared theme: its tokens and the stylesheet built from them."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QColor  # noqa: E402

from uptray.gui.icons import contrast  # noqa: E402
from uptray.gui.style import _DARK, _LIGHT, _TOKEN_NAMES, _build_qss  # noqa: E402

THEMES = {"light": _LIGHT, "dark": _DARK}


def _ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two token colours."""
    return contrast(QColor(first), QColor(second))


def _rule(qss: str, selector: str) -> dict[str, str]:
    """Declarations of one stylesheet rule, keyed by property."""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", qss)
    assert match is not None, selector
    pairs = [part.split(":", 1) for part in match.group(1).split(";") if ":" in part]
    return {key.strip(): value.strip() for key, value in pairs}


def test_every_token_is_defined_in_both_themes() -> None:
    assert _LIGHT.keys() == _DARK.keys() == set(_TOKEN_NAMES)


def test_primary_button_answers_hover_and_press_in_both_themes() -> None:
    """Resting, hover and pressed were the same accent, so the button gave no feedback."""
    for name, tokens in THEMES.items():
        qss = _build_qss(tokens)
        resting = _rule(qss, 'QPushButton[class="primary"]')
        hover = _rule(qss, 'QPushButton[class="primary"]:hover')
        pressed = _rule(qss, 'QPushButton[class="primary"]:pressed')

        assert len({state["background"] for state in (resting, hover, pressed)}) == 3, name
        for state in (resting, hover, pressed):
            ink = state.get("color", resting["color"])  # the label's colour carries over
            assert _ratio(ink, state["background"]) >= 4.5, (name, state)


def test_text_tokens_stay_readable_on_their_backgrounds() -> None:
    for name, tokens in THEMES.items():
        assert _ratio(tokens["text"], tokens["bg"]) >= 4.5, name
        assert _ratio(tokens["muted"], tokens["bg"]) >= 4.5, name
        assert _ratio(tokens["muted"], tokens["card"]) >= 4.5, name
