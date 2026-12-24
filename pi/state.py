from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

ALLOWED_FLAGS: frozenset[str] = frozenset(
    {
        "ble_connected",
        "ringing",
        "roger_cmd",
        "hall_field",
        "auto_lock_armed",
    }
)


def yn(value: bool) -> str:
    """Format a boolean flag for YES/NO console display."""
    return "YES" if value else "NO"


@dataclass
class BoxState:
    serial_alive: bool = False
    ble_connected: bool = False
    ringing: bool = False
    roger_cmd: bool = False
    hall_field: bool = False
    auto_lock_armed: bool = True
    last_heartbeat: float = 0.0
    last_seen_str: str = "--:--:--"

    def mark_heartbeat(self, monotonic_ts: float, wall_ts: str | None = None) -> None:
        self.serial_alive = True
        self.last_heartbeat = monotonic_ts
        self.last_seen_str = wall_ts or datetime.now().strftime("%H:%M:%S")

    def apply_flags(self, patch: dict[str, Any]) -> dict[str, bool]:
        """Apply allowed boolean updates and return only flags that changed."""
        changed: dict[str, bool] = {}
        for key, value in patch.items():
            if key in ALLOWED_FLAGS and isinstance(value, bool):
                if getattr(self, key) != value:
                    setattr(self, key, value)
                    changed[key] = value
        return changed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
