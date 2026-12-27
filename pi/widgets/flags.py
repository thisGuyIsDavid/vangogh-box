"""Color-coded DataTable widget displaying tracked BoxState flags."""

from rich.text import Text
from textual.widgets import DataTable

from state import BoxState, FLAG_SPECS, NOTIFICATION_KEYS

_HEALTH_KEYS = frozenset({"serial_alive", "ble_connected"})

_ACTIVE_STYLES: dict[str, str] = {
    "ringing": "bold bright_red",
    "coffee": "bold #ff8c00",
    "reminder": "bold #38bdf8",
    "in_meeting": "bold #c084fc",
    "cochlear": "bold bright_cyan",
    "roger": "bold bright_white",
    "aux_relay": "bold bright_white",
    "unread_text": "bold bright_cyan",
    "missed_call": "bold bright_yellow",
    "voicemail": "bold bright_yellow",
    "apple_mail": "bold bright_blue",
    "outlook_mail": "bold bright_blue",
    "teams_msg": "bold bright_magenta",
    "google_chat": "bold bright_green",
    "serial_alive": "bold bright_green",
    "ble_connected": "bold bright_green",
}


class FlagRack(DataTable):
    """Tabular readout of tracked BoxState flags driven by FLAG_SPECS."""

    def __init__(self, **kwargs) -> None:
        super().__init__(zebra_stripes=True, **kwargs)
        self._row_keys: dict[str, object] = {}
        self._state_col_key: object = None

    def on_mount(self) -> None:
        self.cursor_type = "none"
        self.add_column("FLAG", width=12)
        self._state_col_key = self.add_column("STATE", width=11)
        self.add_column("TTL", width=7)
        for spec in FLAG_SPECS:
            ttl_label = f"{int(spec.ttl_seconds)}s" if spec.ttl_seconds else "latch"
            initial_state = Text("NO", style="red" if spec.key in _HEALTH_KEYS else "dim")
            row_key = self.add_row(spec.label, initial_state, ttl_label, key=spec.key)
            self._row_keys[spec.key] = row_key

    def sync_state(self, state: BoxState) -> None:
        if self._state_col_key is None:
            return
        for spec in FLAG_SPECS:
            row_key = self._row_keys.get(spec.key)
            if row_key is None:
                continue
            active = bool(state.flags.get(spec.key, False))
            if active:
                if spec.key in NOTIFICATION_KEYS:
                    count = state.notification_counts.get(spec.key, 0)
                    label = f"YES ({count})" if count > 0 else "YES"
                else:
                    label = "YES"
                style = _ACTIVE_STYLES.get(spec.key, "bold white")
            else:
                label = "NO"
                style = "red" if spec.key in _HEALTH_KEYS else "dim"
            self.update_cell(row_key, self._state_col_key, Text(label, style=style))
