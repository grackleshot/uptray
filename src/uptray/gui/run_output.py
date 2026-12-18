"""Display-only handling of rustup's fixed-width terminal progress rows."""

from __future__ import annotations

import re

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
