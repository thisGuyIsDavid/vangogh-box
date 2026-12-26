"""Recurring monotonic desk reminder scheduler for Van Gogh Box."""

from dataclasses import dataclass
from datetime import datetime
import time


@dataclass(frozen=True)
class ReminderSpec:
    """Metadata describing a recurring desk reminder timer."""

    key: str
    message: str
    interval_seconds: float
    active_hours: tuple[int, int] | None = None  # (start_hour, end_hour) 24h local, e.g. (7, 17)
    enabled: bool = True


DEFAULT_REMINDERS: tuple[ReminderSpec, ...] = (
    ReminderSpec(
        "posture",
        "Check your posture",
        interval_seconds=30 * 60.0,
        active_hours=(7, 17),
    ),
)


def _in_active_hours(spec: ReminderSpec, local_dt: datetime) -> bool:
    if spec.active_hours is None:
        return True
    start_hour, end_hour = spec.active_hours
    if start_hour <= end_hour:
        return start_hour <= local_dt.hour < end_hour
    return local_dt.hour >= start_hour or local_dt.hour < end_hour


class ReminderScheduler:
    """Tracks independent recurring timers using time.monotonic()."""

    def __init__(
        self,
        reminders: tuple[ReminderSpec, ...] | list[ReminderSpec] | None = None,
        start_mono: float | None = None,
    ) -> None:
        self.reminders: tuple[ReminderSpec, ...] = tuple(
            DEFAULT_REMINDERS if reminders is None else reminders
        )
        now = time.monotonic() if start_mono is None else start_mono
        self._next_due: dict[str, float] = {
            spec.key: now + max(1.0, spec.interval_seconds)
            for spec in self.reminders
            if spec.enabled
        }

    def tick(
        self,
        now: float | None = None,
        local_dt: datetime | None = None,
    ) -> list[ReminderSpec]:
        """Return reminders due at `now` within active_hours and advance their schedules."""
        current = time.monotonic() if now is None else now
        now_dt = datetime.now() if local_dt is None else local_dt
        due: list[ReminderSpec] = []
        for spec in self.reminders:
            if not spec.enabled:
                continue
            target = self._next_due.get(spec.key)
            if target is None:
                self._next_due[spec.key] = current + max(1.0, spec.interval_seconds)
                continue
            if current >= target:
                if _in_active_hours(spec, now_dt):
                    due.append(spec)
                self._next_due[spec.key] = current + max(1.0, spec.interval_seconds)
        return due

    def reset_all(self, now: float | None = None) -> None:
        """Restart all enabled reminder intervals from `now`."""
        current = time.monotonic() if now is None else now
        for spec in self.reminders:
            if spec.enabled:
                self._next_due[spec.key] = current + max(1.0, spec.interval_seconds)
