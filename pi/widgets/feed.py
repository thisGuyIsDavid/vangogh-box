"""Timestamped, single-tag, color-coded event feed widget."""

from datetime import datetime
import re

from rich.text import Text
from textual.widgets import RichLog

_SOURCE_CLEAN_RE = re.compile(r"[^A-Za-z0-9._:-]+")
_REDUNDANT_PREFIX_RE = re.compile(
    r"^\[(?:PIXELS|HALL|SERIAL|API|XIAO)\]\s+",
    re.IGNORECASE,
)


def sanitize_source(raw: str | None, default: str = "api", max_len: int = 16) -> str:
    if not raw:
        return default
    cleaned = _SOURCE_CLEAN_RE.sub("-", raw.strip()).strip("-.")
    if not cleaned:
        return default
    return cleaned[:max_len]


def _tag_style(tag: str) -> str:
    lower = tag.lower()
    if "err" in lower:
        return "bold bright_red"
    if lower.startswith("api"):
        return "bold bright_green"
    if lower == "pixels":
        return "bold magenta"
    if lower == "xiao":
        return "bold bright_cyan"
    if lower == "hall":
        return "bold #ff8c00"
    if lower == "watchdog":
        return "bold bright_yellow"
    if lower == "boot":
        return "bold bright_blue"
    if lower == "ui":
        return "bold white"
    return "bold cyan"


def _strip_redundant_prefix(message: str) -> str:
    """Remove duplicate leading module tags like '[PIXELS] ' or '[SERIAL] '."""
    return _REDUNDANT_PREFIX_RE.sub("", message, count=1)


class AlertFeed(RichLog):
    """Timestamped event feed for serial, API, and watchdog messages."""

    def __init__(self, **kwargs) -> None:
        super().__init__(highlight=False, markup=False, **kwargs)

    def append_line(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = Text()
        line.append(f"[{ts}] ", style="dim")
        line.append(message)
        self.write(line)

    def append_event(self, source: str | None, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        tag = sanitize_source(source)
        clean_msg = _strip_redundant_prefix(message)
        line = Text()
        line.append(f"[{ts}] ", style="dim")
        line.append(f"[{tag}] ", style=_tag_style(tag))
        line.append(clean_msg)
        self.write(line)
