"""Shared environment-variable parsing and root-only env-file loader for VanGogh Box."""

import os
from pathlib import Path

DEFAULT_ENV_FILE = Path("/etc/vangogh-box/env")


def env_int(name: str, default: int) -> int:
    """Return an integer env var value, or `default` when missing or invalid."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def env_float(name: str, default: float) -> float:
    """Return a float env var value, or `default` when missing or invalid."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def env_bool(name: str, default: bool = False) -> bool:
    """Return a boolean env var value (`1`/`true`/`yes`/`on`), or `default` when unset."""
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def load_env_file(path: Path = DEFAULT_ENV_FILE) -> None:
    """Populate `os.environ` (via `setdefault`) from a root-only KEY=VALUE file."""
    if not path.is_file() or os.geteuid() != 0:
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key, val)
