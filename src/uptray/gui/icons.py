"""Programmatic icon generation for the system tray and dialogs.

Every status is encoded by shape as well as color (numeral / clock / check /
cross / dash / ring / restart arrows) so tray and step states stay readable
without relying on hue alone.
"""

from __future__ import annotations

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

from uptray.gui.style import colors

_SIZE = 64

# Icon size tokens shared by every window (keep the scale small and consistent).
ICON_SM = 16
ICON_MD = 24
ICON_LG = 32
ICON_XL = 48

# Okabe-Ito colorblind-safe palette alongside the default colors.
_PALETTES: dict[str, dict[str, str]] = {
    "default": {
        "idle": "#78909c",
        "checking": "#ffa726",
        "uptodate": "#66bb6a",
        "updates": "#42a5f5",
        "badge": "#e53935",
        "reboot": "#7e57c2",
        "error": "#e53935",
    },
    "colorblind": {
        "idle": "#999999",
        "checking": "#e69f00",
        "uptodate": "#009e73",
        "updates": "#0072b2",
        "badge": "#e69f00",
        "reboot": "#cc79a7",
        "error": "#d55e00",
    },
}

# Tray state -> (palette token, glyph).
_TRAY_KINDS: dict[str, tuple[str, str]] = {
    "idle": ("idle", "blank"),
    "checking": ("checking", "clock"),
    "uptodate": ("uptodate", "check"),
    "updates": ("updates", "arrow"),
    "reboot": ("reboot", "reboot"),
    "error": ("error", "cross"),
}

# In-window status kinds -> (theme token, glyph).
_STATUS_KINDS: dict[str, tuple[str, str]] = {
    "pending": ("muted", "ring"),
    "running": ("accent", "clock"),
    "done": ("success", "check"),
    "failed": ("danger", "cross"),
    "skipped": ("muted", "dash"),
    "warning": ("warning", "triangle"),
}


class IconCache:
    """Cache for generated tray icons to avoid repeated pixmap creation."""

    def __init__(self, style: str = "default") -> None:
        """Create an icon cache using the named palette style."""
        self._style = style if style in _PALETTES else "default"
        self._colors = _PALETTES[self._style]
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
        key = str(count) if count < 100 else "99+"
        if key not in self._updates:
            color, _glyph = _TRAY_KINDS["updates"]
            self._updates[key] = _make_icon(self._colors[color], numeral=key)
        return self._updates[key]

    def _tray_icon(self, kind: str) -> QIcon:
        if kind not in self._cache:
            color, glyph = _TRAY_KINDS[kind]
            self._cache[kind] = _make_icon(self._colors[color], glyph=glyph)
        return self._cache[kind]


def status_pixmap(kind: str, size: int = ICON_SM) -> QPixmap:
    """Return a small status icon (pending/running/done/failed/skipped/warning)."""
    tokens = colors()
    color, glyph = _STATUS_KINDS.get(kind, ("muted", "ring"))
    return _make_icon(tokens[color], glyph=glyph).pixmap(size)


_SPINNER_FRAMES = 8
_spinner_cache: dict[int, list[QPixmap]] = {}


def spinner_pixmaps(size: int = ICON_MD) -> list[QPixmap]:
    """Return rotation frames for a gentle activity spinner (accent color)."""
    cached = _spinner_cache.get(size)
    if cached is not None:
        return cached
    tokens = colors()
    frames: list[QPixmap] = []
    for frame in range(_SPINNER_FRAMES):
        pix = QPixmap(size, size)
        pix.fill(QColor(0, 0, 0, 0))
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(tokens["accent"]), max(2.0, size / 12))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        inset = size * 0.12
        rect = QRectF(inset, inset, size - inset * 2, size - inset * 2)
        start = 90 * 16 - frame * (360 * 16 // _SPINNER_FRAMES)
        p.drawArc(rect, start, 270 * 16)
        p.end()
        frames.append(pix)
    _spinner_cache[size] = frames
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
    icon = QIcon()
    for size in _ICON_SIZES:
        icon.addPixmap(_draw_icon(color, glyph, numeral, size))
    return icon


def _draw_icon(color: str, glyph: str, numeral: str, size: int) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # The geometry below is written for the 64 px master.
    p.scale(size / _SIZE, size / _SIZE)

    # Main circle
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(2, 2, _SIZE - 4, _SIZE - 4)

    p.setBrush(QColor("#ffffff"))
    cx, cy = _SIZE / 2, _SIZE / 2
    if numeral:
        p.resetTransform()  # the numeral is sized in device pixels, so it stays sharp
        _draw_numeral(p, numeral, size)
    elif glyph == "reboot":
        # Circular-arrows style reboot hint drawn from arc segments.
        _draw_reboot_glyph(p, cx, cy)
    elif glyph == "check":
        _draw_check_glyph(p, cx, cy)
    elif glyph == "cross":
        _draw_cross_glyph(p, cx, cy)
    elif glyph == "clock":
        _draw_clock_glyph(p, cx, cy)
    elif glyph == "ring":
        _draw_ring_glyph(p, cx, cy)
    elif glyph == "dash":
        _draw_dash_glyph(p, cx, cy)
    elif glyph == "triangle":
        _draw_triangle_glyph(p, cx, cy, QColor(color))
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


def _draw_numeral(p: QPainter, numeral: str, size: int) -> None:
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
    p.setPen(QColor("#ffffff"))
    p.drawText(QRectF(0, 1, size, size), Qt.AlignmentFlag.AlignCenter, text)


def _white_pen(width: float) -> QPen:
    pen = QPen(QColor("#ffffff"), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _draw_check_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a bold checkmark for the up-to-date/done state."""
    p.setPen(_white_pen(6))
    path = QPainterPath()
    path.moveTo(cx - 12, cy + 1)
    path.lineTo(cx - 3, cy + 10)
    path.lineTo(cx + 13, cy - 10)
    p.drawPath(path)


def _draw_cross_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a bold cross for the failed state."""
    p.setPen(_white_pen(6))
    path = QPainterPath()
    path.moveTo(cx - 10, cy - 10)
    path.lineTo(cx + 10, cy + 10)
    path.moveTo(cx + 10, cy - 10)
    path.lineTo(cx - 10, cy + 10)
    p.drawPath(path)


def _draw_clock_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a clock face for the checking/running state."""
    p.setPen(_white_pen(5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    radius = 15.0
    p.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))
    # Hands: centre -> 12 o'clock -> ~4 o'clock.
    path = QPainterPath()
    path.moveTo(cx, cy)
    path.lineTo(cx, cy - 9)
    path.lineTo(cx + 7, cy + 4)
    p.drawPath(path)


def _draw_ring_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a hollow circle for the pending state."""
    p.setPen(_white_pen(5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    radius = 13.0
    p.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))


def _draw_dash_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a horizontal dash for the skipped state."""
    p.setPen(_white_pen(6))
    p.drawLine(QPointF(cx - 11, cy), QPointF(cx + 11, cy))


def _draw_triangle_glyph(p: QPainter, cx: float, cy: float, disc: QColor) -> None:
    """Draw a warning triangle; body white, exclamation punched in the disc."""
    p.setPen(Qt.PenStyle.NoPen)
    triangle = QPolygonF(
        [
            QPointF(cx, cy - 15),
            QPointF(cx - 15, cy + 11),
            QPointF(cx + 15, cy + 11),
        ]
    )
    p.setBrush(QColor("#ffffff"))
    p.drawPolygon(triangle)
    # Exclamation mark drawn in the disc color so it reads inside the triangle.
    pen = QPen(disc, 4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(cx, cy - 7)
    path.lineTo(cx, cy + 2)
    p.drawPath(path)
    p.setBrush(disc)
    p.drawEllipse(QRectF(cx - 2, cy + 5, 4, 4))


def _draw_reboot_glyph(p: QPainter, cx: float, cy: float) -> None:
    """Draw a two-segment circular arrow suggesting a restart."""
    radius = 14.0
    pen = QPen(QColor("#ffffff"), 4)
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
