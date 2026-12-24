from datetime import datetime

from textual.widgets import RichLog


class AlertFeed(RichLog):
    """Timestamped event feed for serial, API, and watchdog messages."""

    def __init__(self, **kwargs) -> None:
        super().__init__(highlight=False, markup=False, **kwargs)

    def append_line(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.write(f"[{ts}] {message}")
