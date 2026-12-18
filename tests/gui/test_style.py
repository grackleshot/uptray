"""Tests for the shared theme: its tokens and the stylesheet built from them."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

from uptray.gui.icons import contrast  # noqa: E402
from uptray.gui.style import (  # noqa: E402
    _DARK,
    _LIGHT,
    _TOKEN_NAMES,
    _build_qss,
    role_font,
    type_scale,
)

THEMES = {"light": _LIGHT, "dark": _DARK}


def _ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two token colours."""
    return contrast(QColor(first), QColor(second))


def _rule(qss: str, selector: str) -> dict[str, str]:
    """Declarations of one stylesheet rule, keyed by property."""
    match = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", qss)
    assert match is not None, selector
    # A comment may sit inside the braces; without a strip it swallows the next declaration.
    body = re.sub(r"/\*.*?\*/", "", match.group(1), flags=re.DOTALL)
    pairs = [part.split(":", 1) for part in body.split(";") if ":" in part]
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


def test_control_outlines_stand_out_from_their_surroundings() -> None:
    """The shared edge measured 1.2:1 in light and 1.5:1 in dark: outlines nearly vanished."""
    for name, tokens in THEMES.items():
        for surface in ("bg", "card"):
            assert _ratio(tokens["control_border"], tokens[surface]) >= 3.0, (name, surface)
        # Card edges stay quieter than the controls that sit on them.
        assert _ratio(tokens["border"], tokens["bg"]) < _ratio(
            tokens["control_border"], tokens["bg"]
        )


def test_interactive_controls_take_the_strong_edge_and_cards_keep_the_quiet_one() -> None:
    controls = (
        "QPushButton",
        "QLineEdit, QComboBox, QSpinBox, QPlainTextEdit",
        "QComboBox QAbstractItemView",
        "QTreeWidget, QListWidget",
        "QMenu",
    )
    quiet = ("QFrame[card=\"true\"]", "QGroupBox", "QTabWidget::pane", "QToolTip")
    for name, tokens in THEMES.items():
        qss = _build_qss(tokens)
        for selector in controls:
            edge = _rule(qss, selector)["border"]
            assert edge.endswith(tokens["control_border"]), (name, selector)
        for selector in quiet:
            edge = _rule(qss, selector)["border"]
            assert edge.endswith(tokens["border"]), (name, selector)
        for handle in ("QScrollBar::handle:vertical", "QScrollBar::handle:horizontal"):
            assert _rule(qss, handle)["background"] == tokens["control_border"]


def test_type_scale_has_four_roles_taken_from_the_base_font() -> None:
    """Five ad-hoc offsets and a hard-coded 8.5 pt caption sat on a 9 pt base."""
    assert type_scale(9) == {"display": 17.0, "title": 12.0, "body": 9.0, "caption": 8.0}
    for base in (8, 9, 10, 11, 12):
        scale = type_scale(base)
        assert scale["display"] > scale["title"] > scale["body"] > scale["caption"] >= 7.5
        assert scale["body"] == base


def test_role_font_sets_a_roles_size_and_weight() -> None:
    from PySide6.QtGui import QFont

    body = QFont("Sans Serif")
    body.setPointSizeF(9)

    assert role_font(body, "caption").pointSizeF() == 8.0
    assert role_font(body, "display", bold=True).pointSizeF() == 17.0
    assert role_font(body, "display", bold=True).bold()
    assert not role_font(body, "caption").bold()


def test_no_window_sets_its_own_font_offsets_any_more() -> None:
    """Every size comes from the scale, so a desktop font change moves all of it."""
    import re
    from pathlib import Path

    import uptray.gui

    folder = Path(uptray.gui.__file__).parent
    leftovers = [
        path.name
        for path in sorted(folder.glob("*.py"))
        if path.name not in {"icons.py", "style.py"}
        for pattern in (r"pointSizeF\(\)\s*\+", r"font-size:\s*[\d.]+pt", r"setPointSize\(")
        if re.search(pattern, path.read_text(encoding="utf-8"))
    ]

    assert leftovers == []


def test_every_control_that_takes_focus_has_a_focus_rule() -> None:
    """Only buttons and inputs had one; lists, checkboxes and tabs fell back to Fusion."""
    for tokens in THEMES.values():
        qss = _build_qss(tokens)
        ring = "2px solid " + tokens["accent"]
        for selector in (
            "QPushButton:focus",
            "QTabBar::tab:focus",
            "QTreeWidget:focus, QListWidget:focus",
            "QTextEdit:focus, QPlainTextEdit:focus",
        ):
            assert _rule(qss, selector)["border"] == ring, selector
        assert _rule(qss, "QCheckBox:focus, QRadioButton:focus")["outline"] == ring


def _accent_pixels(image: QImage, accent: QColor, area: QRect) -> int:
    """Exact-colour accent pixels inside *area*: a solid 2px ring has hundreds."""
    wanted = accent.name()
    return sum(
        image.pixelColor(x, y).name() == wanted
        for x in range(area.left(), area.right() + 1)
        for y in range(area.top(), area.bottom() + 1)
    )


@pytest.mark.parametrize(
    "control",
    ["checkbox", "tabs", "list", "text"],
)
def test_focus_shows_in_the_accent_colour(qapp, qtbot, control: str) -> None:  # noqa: ANN001
    """Two of the same control: only the one holding focus may show the accent.

    Rules are checked by pixels, not by parsing: a rule can be outranked by a later
    one with equal specificity, as the tab ring was, or draw nothing at all.
    """
    from PySide6.QtWidgets import (
        QCheckBox,
        QHBoxLayout,
        QLabel,
        QListWidget,
        QPlainTextEdit,
        QTabWidget,
        QWidget,
    )

    from uptray.gui.style import apply_theme, colors

    def make() -> QWidget:
        if control == "checkbox":
            return QCheckBox("Enable desktop notifications")
        if control == "tabs":
            tabs = QTabWidget()
            tabs.addTab(QLabel("page one"), "Checking")
            return tabs
        if control == "list":
            listing = QListWidget()
            listing.addItems(["System update", "Firmware"])
            listing.setFixedHeight(80)
            return listing
        edit = QPlainTextEdit("0:00  Started Flatpak")
        edit.setReadOnly(True)
        edit.setFixedHeight(70)
        return edit

    accent = QColor(colors()["accent"])
    row = QWidget()
    apply_theme(row)
    layout = QHBoxLayout(row)
    plain, focused = make(), make()
    layout.addWidget(plain)
    layout.addWidget(focused)
    qtbot.addWidget(row)
    row.show()
    qtbot.waitExposed(row)

    def ring_pixels(widget: QWidget) -> int:
        return _accent_pixels(widget.grab().toImage(), accent, widget.rect())

    def holds_focus() -> bool:
        # A tab widget keeps keyboard focus on its tab bar.
        holder = qapp.focusWidget()
        return holder is not None and focused.isAncestorOf(holder)

    focused.setFocus()
    qtbot.waitUntil(holds_focus)

    qtbot.waitUntil(lambda: ring_pixels(focused) > 20)
    assert ring_pixels(plain) == 0
