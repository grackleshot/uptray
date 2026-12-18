"""Readable recent activity for the Simple run monitor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QFrame, QLabel, QPlainTextEdit, QVBoxLayout

from uptray.gui.style import role_font, tag_card

if TYPE_CHECKING:
    from uptray.gui.run_window import RunWindow


def build_simple_page(win: RunWindow, tokens: dict[str, str]) -> QFrame:
    """Build a compact log preview with wrapping and a stable viewport."""
    page = QFrame()
    tag_card(page)
    layout = QVBoxLayout(page)
    # The activity view's focus ring is 2px wide and sits in these margins, outside
    # the text column: the view reaches 2px past it on the left, right and bottom,
    # and 2px under the heading, and the heading keeps the column's own edges. The
    # text lands exactly where it did before the ring.
    layout.setContentsMargins(14, 10, 14, 8)
    layout.setSpacing(0)

    heading = QLabel("Recent activity")
    heading.setFont(role_font(heading.font(), "title", bold=True))
    heading.setContentsMargins(2, 2, 0, 2)
    layout.addWidget(heading)

    win._activity = QPlainTextEdit()
    win._activity.setReadOnly(True)
    win._activity.setAccessibleName("Recent activity")
    win._activity.setPlaceholderText("Activity will appear as Topgrade reports it.")
    win._activity.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    win._activity.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    win._activity.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    win._activity.setStyleSheet(
        # Rules, not bare declarations: a sheet that starts with declarations cannot
        # also hold the focus rule. The transparent border holds the ring's room; the
        # document keeps its default margin, which absorbs lines Qt breaks past the width.
        f"QPlainTextEdit {{ background: transparent; color: {tokens['text']};"
        " border: 2px solid transparent; padding: 0; }"
        f"QPlainTextEdit:focus {{ border-color: {tokens['accent']}; }}"
    )
    win._activity.setMinimumHeight(58)
    layout.addWidget(win._activity, 1)

    return page
