from datetime import datetime
import re

from textual.widgets import RichLog

_SOURCE_CLEAN_RE = re.compile(r"[^A-Za-z0-9._:-]+")


def sanitize_source(raw: str | None, default: str = "api", max_len: int = 16) -> str:
    if not raw:
        return default
    cleaned = _SOURCE_CLEAN_RE.sub("-", raw.strip()).strip("-.")
    if not cleaned:
        return default
    return cleaned[:max_len]


class AlertFeed(RichLog):
    """Timestamped event feed for serial, API, and watchdog messages."""

    def __init__(self, **kwargs) -> None:
        super().__init__(highlight=False, markup=False, **kwargs)

    def append_line(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.write(f"[{ts}] {message}")

    def append_event(self, source: str | None, message: str) -> None:
        tag = sanitize_source(source)
        self.append_line(f"[{tag}] {message}")
