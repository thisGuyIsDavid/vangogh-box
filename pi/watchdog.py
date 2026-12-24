import asyncio
from collections.abc import Callable
import time

from state import BoxState

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnWatchdogLog = Callable[[str], None]


class StateWatchdog:
    """Monitors XIAO heartbeat staleness and optional auto-clear TTLs on boolean flags."""

    def __init__(
        self,
        state: BoxState,
        stale_after: float = 3.5,
        clear_ble_on_stale: bool = True,
        poll_interval: float = 0.5,
        flag_ttls: dict[str, float] | None = None,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnWatchdogLog | None = None,
    ) -> None:
        self.state = state
        self.stale_after = stale_after
        self.clear_ble_on_stale = clear_ble_on_stale
        self.poll_interval = poll_interval
        self.flag_ttls: dict[str, float] = dict(flag_ttls) if flag_ttls else {}
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log

        self._deadlines: dict[str, float] = {}
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="state-watchdog")
        return self._task

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._deadlines.clear()

    def sync_flags(self, changed: dict[str, bool], ttl_overrides: dict[str, float | None] | None = None) -> None:
        """Arm, refresh, or cancel TTL deadlines after flag updates.

        Pass `ttl_overrides={"ringing": 20.0}` for a one-off TTL, or `{"ringing": None}`
        to disable auto-clear for that specific update.
        """
        now = time.monotonic()
        overrides = ttl_overrides or {}

        for flag, value in changed.items():
            if not value:
                self._deadlines.pop(flag, None)
                continue

            if flag in overrides:
                ttl = overrides[flag]
            else:
                ttl = self.flag_ttls.get(flag)

            if ttl is not None and ttl > 0:
                self._deadlines[flag] = now + ttl

    def clear_deadline(self, flag: str) -> None:
        self._deadlines.pop(flag, None)

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            self.on_log(message)

    def _notify_flags(self, changed: dict[str, bool]) -> None:
        if changed and self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.poll_interval)
                break
            except asyncio.TimeoutError:
                self._tick(time.monotonic())

    def _tick(self, now: float) -> None:
        changed: dict[str, bool] = {}

        # 1. Heartbeat staleness check
        if self.state.serial_alive and self.state.last_heartbeat > 0:
            if (now - self.state.last_heartbeat) > self.stale_after:
                self.state.serial_alive = False
                changed["serial_alive"] = False
                if self.clear_ble_on_stale and self.state.ble_connected:
                    self.state.ble_connected = False
                    changed["ble_connected"] = False
                self._log(
                    f"[WATCHDOG] XIAO heartbeat stale (>{self.stale_after:.1f}s) -> serial_alive=NO"
                )

        # 2. TTL auto-clear check
        expired = [flag for flag, deadline in self._deadlines.items() if now >= deadline]
        if expired:
            patch = {flag: False for flag in expired}
            for flag in expired:
                self._deadlines.pop(flag, None)

            applied = self.state.apply_flags(patch)
            if applied:
                summary = ", ".join(f"{k}=NO" for k in applied)
                self._log(f"[WATCHDOG] TTL expired -> {summary}")
                changed.update(applied)

        if changed:
            self._notify_flags(changed)
