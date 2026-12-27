"""Stdlib-only Pushover notification helper for VanGogh Box.

Reads `VANGOGH_PUSHOVER_USER` and `VANGOGH_PUSHOVER_TOKEN` from the environment
(or `/etc/vangogh-box/env` when invoked directly as root for a smoke test).
Never logs secret values.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request

OnPushoverLog = Callable[[str], None]

PUSHOVER_API_URL = "https://api.pushover.net/1/messages.json"


@dataclass(frozen=True)
class PushoverConfig:
    """Configuration for sending alerts via the Pushover REST API."""

    user_key: str | None = None
    app_token: str | None = None
    timeout_sec: float = 10.0


def config_from_env() -> PushoverConfig:
    """Build a PushoverConfig from VANGOGH_PUSHOVER_* environment variables."""
    user_key = os.environ.get("VANGOGH_PUSHOVER_USER", "").strip() or None
    app_token = os.environ.get("VANGOGH_PUSHOVER_TOKEN", "").strip() or None
    return PushoverConfig(user_key=user_key, app_token=app_token)


class PushoverClient:
    """Async/sync helper for sending Pushover messages (mirrors to Apple Watch)."""

    def __init__(
        self,
        config: PushoverConfig | None = None,
        on_log: OnPushoverLog | None = None,
    ) -> None:
        self.config = config if config is not None else config_from_env()
        self.on_log = on_log

    @property
    def enabled(self) -> bool:
        return bool(self.config.user_key and self.config.app_token)

    @property
    def status(self) -> str:
        return "ready" if self.enabled else "disabled(no env)"

    def send_sync(
        self,
        message: str,
        *,
        title: str = "VanGogh Box",
        priority: int = 0,
        sound: str | None = None,
        url: str | None = None,
        url_title: str | None = None,
        retry: int | None = None,
        expire: int | None = None,
    ) -> bool:
        """Send a Pushover notification synchronously; returns True on HTTP 200."""
        if not self.enabled:
            self._log("Skipped send (Pushover env vars not configured)")
            return False

        payload: dict[str, str] = {
            "token": self.config.app_token or "",
            "user": self.config.user_key or "",
            "title": title,
            "message": message,
            "priority": str(priority),
        }
        if sound:
            payload["sound"] = sound
        if url:
            payload["url"] = url
        if url_title:
            payload["url_title"] = url_title
        if priority == 2:
            payload["retry"] = str(max(30, int(retry or 60)))
            payload["expire"] = str(min(10800, max(60, int(expire or 600))))

        data = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(PUSHOVER_API_URL, data=data, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.config.timeout_sec) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                ok = 200 <= resp.status < 300
                if ok:
                    self._log(f"Sent alert (priority={priority}): {title}")
                else:
                    self._log(f"Unexpected HTTP {resp.status}: {raw[:120]}")
                return ok
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                err_info = json.loads(body).get("errors", body)
            except Exception:
                err_info = body[:120]
            self._log(f"HTTP {exc.code} sending alert: {err_info}")
            return False
        except Exception as exc:
            self._log(f"Send failed: {exc}")
            return False

    async def send(
        self,
        message: str,
        *,
        title: str = "VanGogh Box",
        priority: int = 0,
        sound: str | None = None,
        url: str | None = None,
        url_title: str | None = None,
        retry: int | None = None,
        expire: int | None = None,
    ) -> bool:
        """Send a Pushover notification without blocking the asyncio event loop."""
        return await asyncio.to_thread(
            self.send_sync,
            message,
            title=title,
            priority=priority,
            sound=sound,
            url=url,
            url_title=url_title,
            retry=retry,
            expire=expire,
        )

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass


def _load_env_file(path: Path) -> None:
    if not path.is_file() or os.geteuid() != 0:
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key, val)


def main() -> None:
    _load_env_file(Path("/etc/vangogh-box/env"))
    msg = " ".join(sys.argv[1:]).strip() or "Test notification from VanGogh Box"
    client = PushoverClient(on_log=lambda m: print(f"[pushover] {m}"))
    ok = client.send_sync(msg)
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
