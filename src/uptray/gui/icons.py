"""Programmatic icon generation for the system tray and dialogs.

Tray and window icons share the theme's colour tokens, so one colour means the
same thing everywhere (accent = in progress or waiting to be run, success =
done, warning = attention, danger = failed, muted = nothing to report). Every
status is also encoded by shape (numeral / clock / check / cross / dash / ring /
restart arrows), so it stays readable without relying on hue alone, and each
glyph takes white or near-black ink, whichever stands out more on its disc.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

from uptray.gui.style import colors, is_dark_theme

_SIZE = 64

# Icon size tokens shared by every window (keep the scale small and consistent).
ICON_SM = 16
ICON_MD = 24
ICON_LG = 32
ICON_XL = 48

# Tray state -> theme token.
_TRAY_TOKENS: dict[str, str] = {
    "idle": "muted",
    "checking": "accent",
    "uptodate": "success",
    "updates": "accent",
    "reboot": "warning",
    "error": "danger",
}

# Okabe-Ito hues for the colorblind-safe style. They keep the states apart where
# the theme's green and red would not, on a light or a dark panel alike.
_COLORBLIND: dict[str, str] = {
    "idle": "#999999",
    "checking": "#e69f00",
    "uptodate": "#009e73",
    "updates": "#0072b2",
    "reboot": "#cc79a7",
    "error": "#d55e00",
}

_STYLES = ("default", "colorblind")

# Tray state -> glyph.
_TRAY_GLYPHS: dict[str, str] = {
    "idle": "blank",
    "checking": "clock",
    "uptodate": "check",
    "updates": "arrow",
    "reboot": "reboot",
    "error": "cross",
}

# In-window status kinds -> (theme token, glyph).
_STATUS_KINDS: dict[str, tuple[str, str]] = {
    "pending": ("muted", "ring"),
    "running": ("accent", "clock"),
    "completed": ("muted", "ellipsis"),
    "done": ("success", "check"),
    "failed": ("danger", "cross"),
    "skipped": ("muted", "dash"),
    "unconfirmed": ("muted", "question"),
    "warning": ("warning", "triangle"),
}

# Near-black ink for glyphs on light discs; darker discs take white.
_INK = QColor("#0b0d10")


def _luminance(color: QColor) -> float:
    """Relative luminance of a colour, as WCAG defines it."""
    def linear(channel: float) -> float:
        if channel <= 0.04045:
            return channel / 12.92
        return math.pow((channel + 0.055) / 1.055, 2.4)

    red, green, blue = linear(color.redF()), linear(color.greenF()), linear(color.blueF())
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: QColor, second: QColor) -> float:
    """Return the WCAG contrast ratio between two colours."""
    low, high = sorted((_luminance(first), _luminance(second)))
    return (high + 0.05) / (low + 0.05)


def _ink_for(disc: QColor) -> QColor:
    """White or near-black, whichever stands out more against the disc colour."""
    white = QColor("#ffffff")
    return white if contrast(white, disc) >= contrast(_INK, disc) else _INK


class IconCache:
    """Cache for generated tray icons to avoid repeated pixmap creation."""

    def __init__(self, style: str = "default") -> None:
        """Create an icon cache using the named palette style."""
        self._style = style if style in _STYLES else "default"
        self._dark = is_dark_theme()
        self._cache: dict[str, QIcon] = {}
        self._updates: dict[str, QIcon] = {}

    @property
    def style(self) -> str:
        """Return the active palette name."""
        return self._style

    def idle(self) -> QIcon:
        """Return the idle-state icon (plain dot, no glyph)."""
        return self._tray_icon("idle")

    def application(self) -> QIcon:
        """Use the installed app icon or the plain update arrow, without a count."""
        return QIcon.fromTheme("uptray", self._tray_icon("updates"))

    def checking(self) -> QIcon:
        """Return the checking-state icon (clock glyph)."""
        return self._tray_icon("checking")

    def uptodate(self) -> QIcon:
        """Return the up-to-date icon (checkmark glyph)."""
        return self._tray_icon("uptodate")

    def reboot(self) -> QIcon:
        """Return the reboot-required icon (restart arrows glyph)."""
        return self._tray_icon("reboot")

    def error(self) -> QIcon:
        """Return the check-failed icon (cross glyph)."""
        return self._tray_icon("error")

    def updates(self, count: int) -> QIcon:
        """Return an updates-available icon: the count itself is the marking."""
        self._follow_theme()
        key = str(count) if count < 100 else "99+"
        if key not in self._updates:
            self._updates[key] = _make_icon(self._color("updates"), numeral=key)
        return self._updates[key]

    def _follow_theme(self) -> None:
        """Forget cached icons when the desktop switched between light and dark."""
        dark = is_dark_theme()
        if dark != self._dark:
            self._dark = dark
            self._cache.clear()
            self._updates.clear()

    def _color(self, kind: str) -> str:
        if self._style == "colorblind":
            return _COLORBLIND[kind]
        return colors()[_TRAY_TOKENS[kind]]

    def _tray_icon(self, kind: str) -> QIcon:
        self._follow_theme()
        if kind not in self._cache:
            self._cache[kind] = _make_icon(self._color(kind), _TRAY_GLYPHS[kind])
        return self._cache[kind]


def status_pixmap(kind: str, size: int = ICON_SM) -> QPixmap:
    """Return a small status icon.

    Kinds: pending, running, completed, done, failed, skipped, unconfirmed, warning.
    """
    tokens = colors()
    color, glyph = _STATUS_KINDS.get(kind, ("muted", "ring"))
    return _make_icon(tokens[color], glyph=glyph).pixmap(size)


_SPINNER_FRAMES = 8
_spinner_cache: dict[tuple[int, str], list[QPixmap]] = {}


def spinner_pixmaps(size: int = ICON_MD) -> list[QPixmap]:
    """Return rotation frames for a gentle activity spinner (accent color)."""
    accent = colors()["accent"]
    cached = _spinner_cache.get((size, accent))
    if cached is not None:
        return cached
    frames: list[QPixmap] = []
    for frame in range(_SPINNER_FRAMES):
        pix = QPixmap(size, size)
        pix.fill(QColor(0, 0, 0, 0))
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(accent), max(2.0, size / 12))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        inset = size * 0.12
        rect = QRectF(inset, inset, size - inset * 2, size - inset * 2)
        start = 90 * 16 - frame * (360 * 16 // _SPINNER_FRAMES)
        p.drawArc(rect, start, 270 * 16)
        p.end()
        frames.append(pix)
    _spinner_cache[(size, accent)] = frames
    return frames


_ICON_SIZES = (16, 22, 24, 32, 44, 48, 64)
# Height of the count numeral on the 64 px master, by number of characters.
_NUMERAL_PX = {1: 40, 2: 33, 3: 25}


def _make_icon(color: str, glyph: str = "blank", *, numeral: str = "") -> QIcon:
    """Create a disc icon with a glyph, or with a count as its only marking.

    It is drawn natively at every size it is shown at instead of being scaled
    down from one master, which keeps edges and numerals crisp at the 22 px
    tray.
    """
    disc = QColor(color)
    ink = _ink_for(disc)
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(_draw_icon(disc, ink, glyph, numeral, size))
    return icon


def _draw_icon(disc: QColor, ink: QColor, glyph: str, numeral: str, size: int) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # The geometry below is written for the 64 px master.
    p.scale(size / _SIZE, size / _SIZE)

    # Main circle
    p.setBrush(disc)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(2, 2, _SIZE - 4, _SIZE - 4)

    p.setBrush(ink)
    cx, cy = _SIZE / 2, _SIZE / 2
    if numeral:
        p.resetTransform()  # the numeral is sized in device pixels, so it stays sharp
        _draw_numeral(p, numeral, size, ink)
    elif glyph == "reboot":
        # Circular-arrows style reboot hint drawn from arc segments.
        _draw_reboot_glyph(p, cx, cy, ink)
    elif glyph == "check":
        _draw_check_glyph(p, cx, cy, ink)
    elif glyph == "cross":
        _draw_cross_glyph(p, cx, cy, ink)
    elif glyph == "clock":
        _draw_clock_glyph(p, cx, cy, ink)
    elif glyph == "ring":
        _draw_ring_glyph(p, cx, cy, ink)
    elif glyph == "ellipsis":
        for offset in (-12, 0, 12):
            p.drawEllipse(QPointF(cx + offset, cy), 4, 4)
    elif glyph == "dash":
        _draw_dash_glyph(p, cx, cy, ink)
    elif glyph == "question":
        _draw_question_glyph(p, cx, cy, ink)
    elif glyph == "triangle":
        _draw_triangle_glyph(p, cx, cy, disc, ink)
    elif glyph == "arrow":
        arrow = QPolygonF(
            [
                QPointF(cx, cy - 16),
                QPointF(cx - 10, cy - 2),
                QPointF(cx - 5, cy - 2),
                QPointF(cx - 5, cy + 12),
                QPointF(cx + 5, cy + 12),
                QPointF(cx + 5, cy - 2),
                QPointF(cx + 10, cy - 2),
            ]
        )
        p.drawPolygon(arrow)
    # glyph == "blank": no glyph, plain disc.

    p.end()
    return pix


def _draw_numeral(p: QPainter, numeral: str, size: int, ink: QColor) -> None:
    """Draw the update count as the icon's main element, fitted inside the disc."""
    available = size - 7  # the disc is 4 px narrower than the icon on the 64 px master

    def fitted(text: str) -> QFont | None:
        """A bold font as large as the table allows, shrunk until the text fits."""
        font = QFont("sans-serif")
        font.setWeight(QFont.Weight.Bold)
        pixel = max(7, round(_NUMERAL_PX[min(len(text), 3)] * size / _SIZE))
        while True:
            font.setPixelSize(pixel)
            if QFontMetrics(font).horizontalAdvance(text) <= available:
                return font
            if pixel <= 7:
                return None
            pixel -= 1

    font, text = fitted(numeral), numeral
    if font is None and numeral.endswith("+"):
        # At the smallest size "99" stands in for "99+", which would not fit.
        font, text = fitted(numeral[:-1]), numeral[:-1]
    if font is None:
        font = QFont("sans-serif")
        font.setWeight(QFont.Weight.Bold)
        font.setPixelSize(7)
    p.setFont(font)
    p.setPen(ink)
    p.drawText(QRectF(0, 1, size, size), Qt.AlignmentFlag.AlignCenter, text)


def _pen(ink: QColor, width: float) -> QPen:
    pen = QPen(ink, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_check_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a bold checkmark for the up-to-date/done state."""
    p.setPen(_pen(ink, 6))
    path = QPainterPath()
    path.moveTo(cx - 12, cy + 1)
    path.lineTo(cx - 3, cy + 10)
    path.lineTo(cx + 13, cy - 10)
    p.drawPath(path)


def _draw_cross_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a bold cross for the failed state."""
    p.setPen(_pen(ink, 6))
    path = QPainterPath()
    path.moveTo(cx - 10, cy - 10)
    path.lineTo(cx + 10, cy + 10)
    path.moveTo(cx + 10, cy - 10)
    path.lineTo(cx - 10, cy + 10)
    p.drawPath(path)


def _draw_clock_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a clock face for the checking/running state."""
    p.setPen(_pen(ink, 5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    radius = 15.0
    p.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))
    # Hands: centre -> 12 o'clock -> ~4 o'clock.
    path = QPainterPath()
    path.moveTo(cx, cy)
    path.lineTo(cx, cy - 9)
    path.lineTo(cx + 7, cy + 4)
    p.drawPath(path)


def _draw_ring_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a hollow circle for the pending state."""
    p.setPen(_pen(ink, 5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    radius = 13.0
    p.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))


def _draw_dash_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a horizontal dash for the skipped state."""
    p.setPen(_pen(ink, 6))
    p.drawLine(QPointF(cx - 11, cy), QPointF(cx + 11, cy))


def _draw_question_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a question mark for a step whose outcome the run never confirmed."""
    p.setPen(_pen(ink, 6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    # The hook runs from the left, over the top, to the bottom of its own circle.
    p.drawArc(QRectF(cx - 8, cy - 17, 16, 16), 200 * 16, -290 * 16)
    p.drawLine(QPointF(cx, cy - 1), QPointF(cx, cy + 3))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(ink)
    p.drawEllipse(QPointF(cx, cy + 12), 3.5, 3.5)


def _draw_triangle_glyph(
    p: QPainter, cx: float, cy: float, disc: QColor, ink: QColor
) -> None:
    """Draw a warning triangle: ink body, exclamation punched in the disc colour."""
    p.setPen(Qt.PenStyle.NoPen)
    triangle = QPolygonF(
        [
            QPointF(cx, cy - 15),
            QPointF(cx - 15, cy + 11),
            QPointF(cx + 15, cy + 11),
        ]
    )
    p.setBrush(ink)
    p.drawPolygon(triangle)
    # Exclamation mark drawn in the disc colour so it reads inside the triangle.
    pen = QPen(disc, 4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(cx, cy - 7)
    path.lineTo(cx, cy + 2)
    p.drawPath(path)
    p.setBrush(disc)
    p.drawEllipse(QRectF(cx - 2, cy + 5, 4, 4))


def _draw_reboot_glyph(p: QPainter, cx: float, cy: float, ink: QColor) -> None:
    """Draw a two-segment circular arrow suggesting a restart."""
    radius = 14.0
    pen = QPen(ink, 4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
    p.drawArc(rect, 30 * 16, 120 * 16)
    p.drawArc(rect, 210 * 16, 120 * 16)

    # Arrowheads at each arc end.
    p.setPen(Qt.PenStyle.NoPen)
    head_a = QPolygonF(
        [
            QPointF(cx + radius * 0.87, cy - radius * 0.5),
            QPointF(cx + radius * 0.4, cy - radius * 0.75),
            QPointF(cx + radius * 0.75, cy - radius * 0.05),
        ]
    )
    head_b = QPolygonF(
        [
            QPointF(cx - radius * 0.87, cy + radius * 0.5),
            QPointF(cx - radius * 0.4, cy + radius * 0.75),
            QPointF(cx - radius * 0.75, cy + radius * 0.05),
        ]
    )
    p.drawPolygon(head_a)
    p.drawPolygon(head_b)
