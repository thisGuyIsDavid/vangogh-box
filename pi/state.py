"""Single source of truth for Van Gogh Box state flags and heartbeat tracking."""

from dataclasses import dataclass, field


def yn(value: bool) -> str:
    """Format a boolean flag value for logs and UI labels."""
    return "YES" if value else "NO"


@dataclass(frozen=True)
class FlagSpec:
    """Metadata describing a tracked boolean flag in BoxState."""

    key: str
    label: str
    default: bool = False
    ttl_seconds: float | None = None


FLAG_SPECS: tuple[FlagSpec, ...] = (
    FlagSpec("ringing", "RINGING", default=False, ttl_seconds=30.0),
    FlagSpec("door_open", "DOOR", default=False, ttl_seconds=120.0),
    FlagSpec("cochlear", "COCHLEAR", default=False, ttl_seconds=None),
    FlagSpec("serial_alive", "XIAO", default=False, ttl_seconds=None),
    FlagSpec("ble_connected", "BLE", default=False, ttl_seconds=None),
)

FLAG_KEYS: frozenset[str] = frozenset(spec.key for spec in FLAG_SPECS)
FLAG_LABELS: dict[str, str] = {spec.key: spec.label for spec in FLAG_SPECS}
FLAG_TTLS: dict[str, float] = {
    spec.key: spec.ttl_seconds
    for spec in FLAG_SPECS
    if spec.ttl_seconds is not None
}


@dataclass
class BoxState:
    """Central runtime state shared across API, serial, GPIO, watchdog, pixels, and UI."""

    flags: dict[str, bool] = field(
        default_factory=lambda: {spec.key: spec.default for spec in FLAG_SPECS}
    )
    last_api_source: str | None = None
    last_heartbeat_mono: float | None = None
    last_heartbeat_ts: str | None = None

    @property
    def serial_alive(self) -> bool:
        """Whether the Seeed XIAO serial link is currently alive."""
        return bool(self.flags.get("serial_alive", False))

    @serial_alive.setter
    def serial_alive(self, value: bool) -> None:
        self.flags["serial_alive"] = bool(value)

    def mark_heartbeat(self, mono_ts: float, wall_ts: str | None = None) -> None:
        """Record a serial heartbeat timestamp and mark the XIAO link alive."""
        self.flags["serial_alive"] = True
        self.last_heartbeat_mono = mono_ts
        if wall_ts is not None:
            self.last_heartbeat_ts = wall_ts

    def apply_flags(self, patch: dict[str, object]) -> dict[str, bool]:
        """Apply boolean updates for known FLAG_KEYS and return only changed entries."""
        changed: dict[str, bool] = {}
        for key, value in patch.items():
            if key not in FLAG_KEYS or not isinstance(value, bool):
                continue
            if self.flags.get(key) != value:
                self.flags[key] = value
                changed[key] = value
        return changed

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable snapshot of the current state."""
        return {
            "flags": dict(self.flags),
            **self.flags,
            "last_api_source": self.last_api_source,
            "last_heartbeat_ts": self.last_heartbeat_ts,
        }
