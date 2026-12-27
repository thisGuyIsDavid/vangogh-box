"""Color-coded DataTable displaying active ANCS alert previews (type, sender, preview)."""

from rich.text import Text
from textual.widgets import DataTable

from state import BoxState

_TYPE_STYLES: dict[str, str] = {
    "ringing": "bold bright_red",
    "missed_call": "bold bright_yellow",
    "voicemail": "bold bright_yellow",
    "unread_text": "bold bright_cyan",
    "apple_mail": "bold bright_blue",
    "outlook_mail": "bold bright_blue",
    "teams_msg": "bold bright_magenta",
    "google_chat": "bold bright_green",
}


class PreviewBox(DataTable):
    """Tabular readout of active ANCS alert previews, newest first."""

    def __init__(self, **kwargs) -> None:
        super().__init__(zebra_stripes=True, **kwargs)
        self._last_signature: tuple[tuple[str, ...], ...] = ()

    def on_mount(self) -> None:
        self.cursor_type = "none"
        self.add_column("TYPE", width=10)
        self.add_column("FROM", width=20)
        self.add_column("PREVIEW", width=80)

    def sync_state(self, state: BoxState) -> None:
        entries = list(reversed(list(state.active_alerts.values())))
        sig = tuple(
            (e.get("id", ""), e.get("kind", ""), e.get("name", ""), e.get("preview", ""))
            for e in entries
        )
        if sig == self._last_signature:
            return
        self._last_signature = sig

        self.clear(columns=False)
        for entry in entries:
            kind = entry.get("kind", "")
            label = entry.get("label", kind.upper())
            name = entry.get("name", "")
            preview = entry.get("preview", "")
            self.add_row(
                Text(label, style=_TYPE_STYLES.get(kind, "bold white")),
                Text(name, style="bold white"),
                Text(preview, style="#d4d4d8"),
            )
