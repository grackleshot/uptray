"""Track terminal activity independently of how Verbose renders the output."""

from __future__ import annotations

import re

# npm's Unicode and ASCII progress frames. A read may contain several frames
# or just a single glyph, with the cursor controls in a separate read.
SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏-\\|/"


class OutputActivity:
    """Recognize visible output across PTY reads without buffering control strings."""

    def __init__(self) -> None:
        self._state = "text"

    def feed(self, text: str) -> bool:
        """Count text, including partial lines and percentages, but ignore redraws."""
        active = False
        # Consume the whole chunk even after seeing text: the last bytes may
        # open an escape sequence whose parameters arrive in the next read.
        for char in text:
            if char in "\r\n\x18\x1a":
                self._state = "text"
            elif char == "\x1b":
                self._state = "escape"
            elif self._state == "string":
                # OSC titles and progress metadata end with BEL or ESC \.
                if char in "\x07\x9c":
                    self._state = "text"
            elif self._state == "escape":
                if char == "[":
                    self._state = "csi"
                elif char in "]PX^_":
                    self._state = "string"
                elif not " " <= char <= "/":
                    self._state = "text"
            elif self._state == "csi":
                if "@" <= char <= "~":
                    self._state = "text"
            elif char == "\x9b":
                self._state = "csi"
            elif char in "\x90\x98\x9d\x9e\x9f":
                self._state = "string"
            elif char.isprintable() and char != " " and char not in SPINNER_FRAMES:
                active = True
        return active


# rustup concatenates 80-column rows and then moves up by the number of
# wraps it expected. At other widths this overwrites unrelated output.
_START = "\r\x1b[1m"
_COLOR = re.compile(r"\x1b\[[0-9;]*m")
_UP = re.compile(r"\x1b\[\d{1,3}A$")
_COMPONENT = re.compile(
    r" *([\w.-]+) (downloading|unpacking|pending installation|installing|installed) "
)
_WIDTH = 80


class RunOutput:
    """Replace recognized redraws with one line per component state change."""

    def __init__(self) -> None:
        self._states: dict[str, str] = {}
        self.pending = ""

    def feed(self, text: str) -> str:
        data = self.pending + text
        self.pending = ""
        parts = data.split("\r")
        result = [parts[0]]
        for index, part in enumerate(parts[1:], 1):
            frame = "\r" + part
            if (
                index == len(parts) - 1
                and "\n" not in part
                and len(frame) <= 4096
                and (frame.startswith(_START) or _START.startswith(frame))
            ):
                self.pending = frame
                break
            result.append(self._render(frame))
        return "".join(result)

    def flush(self) -> str:
        """Never hold a possible prompt indefinitely while waiting for a CR."""
        frame, self.pending = self.pending, ""
        return self._render(frame)

    def _render(self, frame: str) -> str:
        if not frame.startswith(_START) or len(frame) > 4096:
            self._states.clear()
            return frame
        plain = _UP.sub("", _COLOR.sub("", frame[1:]))
        if not plain or len(plain) % _WIDTH or not plain.isprintable():
            self._states.clear()
            return frame
        rows = []
        for start in range(0, len(plain), _WIDTH):
            match = _COMPONENT.match(plain[start:start + _WIDTH])
            if not match:
                self._states.clear()
                return frame
            rows.append((match[1], match[2]))
        lines = []
        for name, status in rows:
            if self._states.get(name) != status:
                lines.append(f"{name} {status}\r\n")
                self._states[name] = status
        return "".join(lines)
