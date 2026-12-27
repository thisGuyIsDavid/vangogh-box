"""Large-numeral notification count bar mounted below the main status banner."""

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Digits, Label

from state import BoxState, FLAG_LABELS, NOTIFICATION_KEYS

_TILE_COLOR_CLASSES: dict[str, str] = {
    "unread_text": "tone-cyan",
    "missed_call": "tone-yellow",
    "voicemail": "tone-yellow",
    "apple_mail": "tone-blue",
    "outlook_mail": "tone-blue",
    "teams_msg": "tone-magenta",
    "google_chat": "tone-green",
}


class CountBar(Horizontal):
    """Horizontal bar of large Digits counters with centered source labels below."""

    DEFAULT_CSS = """
    CountBar {
        height: 6;
        width: 1fr;
        margin: 0 0 0 0;
        padding: 0 1;
        background: $panel;
        border: tall $primary;
    }
    CountBar .count-tile {
        width: 1fr;
        height: 1fr;
        align: center middle;
        content-align: center middle;
    }
    CountBar .count-digits {
        width: 1fr;
        height: 3;
        text-align: center;
        text-style: bold;
        color: #52525b;
    }
    CountBar .count-label {
        width: 1fr;
        height: 1;
        text-align: center;
        color: #71717a;
    }
    CountBar .count-tile.active.tone-cyan .count-digits {
        color: #22d3ee;
    }
    CountBar .count-tile.active.tone-cyan .count-label {
        color: #a5f3fc;
    }
    CountBar .count-tile.active.tone-yellow .count-digits {
        color: #facc15;
    }
    CountBar .count-tile.active.tone-yellow .count-label {
        color: #fef08a;
    }
    CountBar .count-tile.active.tone-blue .count-digits {
        color: #60a5fa;
    }
    CountBar .count-tile.active.tone-blue .count-label {
        color: #bfdbfe;
    }
    CountBar .count-tile.active.tone-magenta .count-digits {
        color: #e879f9;
    }
    CountBar .count-tile.active.tone-magenta .count-label {
        color: #f5d0fe;
    }
    CountBar .count-tile.active.tone-green .count-digits {
        color: #34d399;
    }
    CountBar .count-tile.active.tone-green .count-label {
        color: #a7f3d0;
    }
    """

    def compose(self) -> ComposeResult:
        for key in NOTIFICATION_KEYS:
            tone = _TILE_COLOR_CLASSES.get(key, "tone-cyan")
            with Vertical(id=f"tile-{key}", classes=f"count-tile {tone}"):
                yield Digits("0", id=f"digits-{key}", classes="count-digits")
                yield Label(FLAG_LABELS.get(key, key.upper()), classes="count-label")

    def sync_state(self, state: BoxState) -> None:
        for key in NOTIFICATION_KEYS:
            count = max(0, int(state.notification_counts.get(key, 0)))
            active = count > 0 or bool(state.flags.get(key, False))
            try:
                digits = self.query_one(f"#digits-{key}", Digits)
                digits.update(str(count))
                tile = self.query_one(f"#tile-{key}", Vertical)
                tile.set_class(active, "active")
            except Exception:
                pass
