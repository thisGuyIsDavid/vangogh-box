from textual.widgets import DataTable

from state import BoxState, FLAG_SPECS


class FlagRack(DataTable):
    """Tabular readout of tracked BoxState flags driven by FLAG_SPECS."""

    def __init__(self, **kwargs) -> None:
        super().__init__(zebra_stripes=True, **kwargs)
        self._row_keys: dict[str, object] = {}

    def on_mount(self) -> None:
        self.cursor_type = "none"
        self.add_columns("FLAG", "STATE", "TTL")
        for spec in FLAG_SPECS:
            ttl_label = f"{int(spec.ttl_seconds)}s" if spec.ttl_seconds else "latch"
            row_key = self.add_row(spec.label, "NO", ttl_label, key=spec.key)
            self._row_keys[spec.key] = row_key

    def sync_state(self, state: BoxState) -> None:
        for spec in FLAG_SPECS:
            row_key = self._row_keys.get(spec.key)
            if row_key is None:
                continue
            active = bool(state.flags.get(spec.key, False))
            label = "YES" if active else "NO"
            self.update_cell(row_key, "STATE", label)
