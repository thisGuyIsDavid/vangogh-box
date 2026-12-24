from dataclasses import dataclass, field
import time

from state import BoxState, FLAG_TTLS


@dataclass
class StateWatchdog:
    """Expires transient flags based on FLAG_TTLS without touching latched flags."""

    last_updated: dict[str, float] = field(default_factory=dict)

    def touch(self, keys: list[str] | tuple[str, ...] | set[str], now: float | None = None) -> None:
        ts = time.monotonic() if now is None else now
        for key in keys:
            if key in FLAG_TTLS:
                self.last_updated[key] = ts

    def expire_stale(self, state: BoxState, now: float | None = None) -> dict[str, bool]:
        ts = time.monotonic() if now is None else now
        expired: dict[str, bool] = {}
        for key, ttl in FLAG_TTLS.items():
            if not state.flags.get(key, False):
                continue
            updated_at = self.last_updated.get(key)
            if updated_at is not None and (ts - updated_at) >= ttl:
                state.flags[key] = False
                expired[key] = False
                self.last_updated.pop(key, None)
        return expired
