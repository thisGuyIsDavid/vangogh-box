from textual.widgets import DataTable

from state import BoxState, FLAG_SPECS, NOTIFICATION_KEYS


class FlagRack(DataTable):
    """Tabular readout of tracked BoxState flags driven by FLAG_SPECS."""

    def __init__(self, **kwargs) -> None:
        super().__init__(zebra_stripes=True, **kwargs)
        self._row_keys: dict[str, object] = {}
        self._state_col_key: object = None

    def on_mount(self) -> None:
        self.cursor_type = "none"
        _flag_col, state_col, _ttl_col = self.add_columns("FLAG", "STATE", "TTL")
        self._state_col_key = state_col
        for spec in FLAG_SPECS:
            ttl_label = f"{int(spec.ttl_seconds)}s" if spec.ttl_seconds else "latch"
            row_key = self.add_row(spec.label, "NO", ttl_label, key=spec.key)
            self._row_keys[spec.key] = row_key

    def sync_state(self, state: BoxState) -> None:
        if self._state_col_key is None:
            return
        for spec in FLAG_SPECS:
            row_key = self._row_keys.get(spec.key)
            if row_key is None:
                continue
            active = bool(state.flags.get(spec.key, False))
            if active and spec.key in NOTIFICATION_KEYS:
                count = state.notification_counts.get(spec.key, 0)
                label = f"YES ({count})" if count > 0 else "YES"
            else:
                label = "YES" if active else "NO"
            self.update_cell(row_key, self._state_col_key, label)
