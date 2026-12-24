from textual.widgets import DataTable

from state import BoxState, yn

FLAG_KEYS: tuple[str, ...] = (
    "serial_alive",
    "ble_connected",
    "ringing",
    "roger_cmd",
    "hall_field",
    "auto_lock_armed",
)


class FlagRack(DataTable):
    """DataTable wrapper that owns its ColumnKeys to avoid lookup mismatches."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._col_keys: dict[str, object] = {}

    def init_rows(self, state: BoxState) -> None:
        flag_col, state_col, updated_col = self.add_columns("FLAG", "STATE", "UPDATED")
        self._col_keys = {
            "FLAG": flag_col,
            "STATE": state_col,
            "UPDATED": updated_col,
        }
        ts = state.last_seen_str
        for key in FLAG_KEYS:
            value = bool(getattr(state, key))
            self.add_row(key.upper(), yn(value), ts, key=key)

    def sync(self, state: BoxState) -> None:
        if not self._col_keys:
            return
        ts = state.last_seen_str
        for key in FLAG_KEYS:
            value = bool(getattr(state, key))
            self.update_cell(key, self._col_keys["STATE"], yn(value))
            self.update_cell(key, self._col_keys["UPDATED"], ts)
