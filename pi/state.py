"""Single source of truth for VanGogh Box state flags and heartbeat tracking."""

from dataclasses import dataclass, field


def yn(value: bool) -> str:
    """Format a boolean flag value for logs and UI labels."""
    return "YES" if value else "NO"


def _parse_notification_count(raw_count: object) -> int | None:
    """Normalize a snapshot count to a non-negative int, or None if unsupported."""
    if isinstance(raw_count, bool):
        return 1 if raw_count else 0
    if isinstance(raw_count, int):
        return max(0, raw_count)
    return None


@dataclass(frozen=True)
class FlagSpec:
    """Metadata describing a tracked boolean flag in BoxState."""

    key: str
    label: str
    default: bool = False
    ttl_seconds: float | None = None


FLAG_SPECS: tuple[FlagSpec, ...] = (
    FlagSpec("ringing", "RINGING", default=False, ttl_seconds=30.0),
    FlagSpec("coffee", "COFFEE", default=False, ttl_seconds=120.0),
    FlagSpec("reminder", "REMINDER", default=False, ttl_seconds=60.0),
    FlagSpec("in_meeting", "MEETING", default=False, ttl_seconds=None),
    FlagSpec("cochlear", "COCHLEAR", default=False, ttl_seconds=None),
    FlagSpec("roger", "ROGER", default=False, ttl_seconds=None),
    FlagSpec("aux_relay", "RELAY2", default=False, ttl_seconds=None),
    FlagSpec("unread_text", "TEXT", default=False, ttl_seconds=None),
    FlagSpec("missed_call", "MISSED", default=False, ttl_seconds=None),
    FlagSpec("voicemail", "VOICEMAIL", default=False, ttl_seconds=None),
    FlagSpec("apple_mail", "MAIL", default=False, ttl_seconds=None),
    FlagSpec("outlook_mail", "OUTLOOK", default=False, ttl_seconds=None),
    FlagSpec("teams_msg", "TEAMS", default=False, ttl_seconds=None),
    FlagSpec("google_chat", "GCHAT", default=False, ttl_seconds=None),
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
NOTIFICATION_KEYS: tuple[str, ...] = (
    "unread_text",
    "missed_call",
    "voicemail",
    "apple_mail",
    "outlook_mail",
    "teams_msg",
    "google_chat",
)


@dataclass
class BoxState:
    """Central runtime state shared across API, serial, GPIO, watchdog, pixels, and UI."""

    flags: dict[str, bool] = field(
        default_factory=lambda: {spec.key: spec.default for spec in FLAG_SPECS}
    )
    notification_counts: dict[str, int] = field(
        default_factory=lambda: {key: 0 for key in NOTIFICATION_KEYS}
    )
    active_alerts: dict[str, dict[str, str]] = field(default_factory=dict)
    active_reminder: str | None = None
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

    def upsert_alert(
        self,
        alert_id: str | int,
        kind: str,
        name: str,
        preview: str,
        wall_ts: str = "",
    ) -> bool:
        """Insert or update an active ANCS alert preview record."""
        key = str(alert_id)
        entry = {
            "id": key,
            "kind": kind,
            "label": FLAG_LABELS.get(kind, kind.upper()),
            "name": name.strip() or "(unknown)",
            "preview": preview.strip(),
            "ts": wall_ts,
        }
        changed = self.active_alerts.get(key) != entry
        self.active_alerts.pop(key, None)
        self.active_alerts[key] = entry
        return changed

    def remove_alert(self, alert_id: str | int) -> bool:
        """Remove an active alert preview record by alert_id."""
        return self.active_alerts.pop(str(alert_id), None) is not None

    def _drop_alerts_for_kinds(self, kinds: set[str]) -> None:
        """Remove all active alert previews whose `kind` is in `kinds`."""
        stale_ids = [
            aid for aid, entry in self.active_alerts.items() if entry.get("kind") in kinds
        ]
        for aid in stale_ids:
            self.active_alerts.pop(aid, None)

    def record_notification(self, key: str) -> dict[str, bool]:
        """Increment a notification counter and mark its flag active."""
        if key not in NOTIFICATION_KEYS:
            return {}
        self.notification_counts[key] = self.notification_counts.get(key, 0) + 1
        self.flags[key] = True
        return {key: True}

    def decrement_notification(self, key: str) -> dict[str, bool]:
        """Decrement a notification counter and clear its flag when it reaches zero."""
        if key not in NOTIFICATION_KEYS:
            return {}
        current = max(0, self.notification_counts.get(key, 0) - 1)
        self.notification_counts[key] = current
        new_active = current > 0
        self.flags[key] = new_active
        return {key: new_active}

    def sync_notifications(self, counts: dict[str, object]) -> dict[str, bool]:
        """Reconcile notification counts and flags against an authoritative phone snapshot."""
        changed: dict[str, bool] = {}
        cleared_kinds: set[str] = set()
        for key in NOTIFICATION_KEYS:
            if key not in counts:
                continue
            new_count = _parse_notification_count(counts[key])
            if new_count is None:
                continue

            old_count = self.notification_counts.get(key, 0)
            old_active = bool(self.flags.get(key, False))
            new_active = new_count > 0

            self.notification_counts[key] = new_count
            self.flags[key] = new_active

            if new_count != old_count or new_active != old_active:
                changed[key] = new_active
            if new_count == 0:
                cleared_kinds.add(key)
        if cleared_kinds:
            self._drop_alerts_for_kinds(cleared_kinds)
        return changed

    def clear_notifications(
        self,
        keys: tuple[str, ...] | list[str] | None = None,
    ) -> dict[str, bool]:
        """Clear notification flags, reset counts to zero, and drop matching alert previews."""
        targets = NOTIFICATION_KEYS if keys is None else tuple(keys)
        changed: dict[str, bool] = {}
        for key in targets:
            if key not in NOTIFICATION_KEYS:
                continue
            had_count = self.notification_counts.get(key, 0) > 0
            was_active = bool(self.flags.get(key, False))
            self.notification_counts[key] = 0
            self.flags[key] = False
            if had_count or was_active:
                changed[key] = False
        self._drop_alerts_for_kinds(set(targets))
        return changed

    def apply_flags(self, patch: dict[str, object]) -> dict[str, bool]:
        """Apply boolean updates for known FLAG_KEYS and return only changed entries."""
        changed: dict[str, bool] = {}
        cleared_kinds: set[str] = set()
        for key, value in patch.items():
            if key not in FLAG_KEYS or not isinstance(value, bool):
                continue
            if self.flags.get(key) != value:
                self.flags[key] = value
                changed[key] = value
            if key in NOTIFICATION_KEYS and not value:
                self.notification_counts[key] = 0
                cleared_kinds.add(key)
            if key == "reminder" and not value:
                self.active_reminder = None
        if cleared_kinds:
            self._drop_alerts_for_kinds(cleared_kinds)
        return changed

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable snapshot of the current state."""
        return {
            "flags": dict(self.flags),
            **self.flags,
            "notification_counts": dict(self.notification_counts),
            "active_alerts": list(self.active_alerts.values()),
            "active_reminder": self.active_reminder,
            "last_api_source": self.last_api_source,
            "last_heartbeat_ts": self.last_heartbeat_ts,
        }
