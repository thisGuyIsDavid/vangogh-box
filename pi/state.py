from dataclasses import dataclass, field


@dataclass(frozen=True)
class FlagSpec:
    key: str
    label: str
    default: bool = False
    ttl_seconds: float | None = None


FLAG_SPECS: tuple[FlagSpec, ...] = (
    FlagSpec("ringing", "RINGING", default=False, ttl_seconds=30.0),
    FlagSpec("door_open", "DOOR", default=False, ttl_seconds=120.0),
    FlagSpec("cochlear", "COCHLEAR", default=False, ttl_seconds=None),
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
    flags: dict[str, bool] = field(
        default_factory=lambda: {spec.key: spec.default for spec in FLAG_SPECS}
    )
    last_api_source: str | None = None

    def apply_flags(self, patch: dict[str, object]) -> dict[str, bool]:
        changed: dict[str, bool] = {}
        for key, value in patch.items():
            if key not in FLAG_KEYS or not isinstance(value, bool):
                continue
            if self.flags.get(key) != value:
                self.flags[key] = value
                changed[key] = value
        return changed

    def to_dict(self) -> dict[str, object]:
        return {
            "flags": dict(self.flags),
            **self.flags,
            "last_api_source": self.last_api_source,
        }
