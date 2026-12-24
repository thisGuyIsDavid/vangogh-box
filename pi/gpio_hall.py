"""GPIO Hall-effect sensor bridge mapping door state into BoxState."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from state import BoxState, yn

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnHallLog = Callable[[str], None]


@dataclass(frozen=True)
class HallConfig:
    """Configuration for the gpiozero Hall-effect sensor input."""

    pin: int = 27
    pull_up: bool = True
    active_state: bool | None = None
    bounce_time: float = 0.05
    dry_run: bool = False


class HallSensorBridge:
    """Bridges gpiozero Hall sensor events into BoxState.flags['door_open'] on the UI thread."""

    def __init__(
        self,
        app: Any,
        state: BoxState,
        config: HallConfig | None = None,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnHallLog | None = None,
    ) -> None:
        self.app = app
        self.state = state
        self.config = config or HallConfig()
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self._sensor: Any | None = None
        self.status: str = "disabled"

    def start(self) -> str:
        """Start listening on the configured GPIO pin, or fall back to dry-run."""
        if self._sensor is not None:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            self._log(f"[HALL] Dry-run enabled on GPIO {self.config.pin}")
            return self.status

        try:
            from gpiozero import DigitalInputDevice  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"[HALL] gpiozero unavailable ({exc}); running without GPIO")
            return self.status

        try:
            device = DigitalInputDevice(
                self.config.pin,
                pull_up=self.config.pull_up,
                active_state=self.config.active_state,
                bounce_time=self.config.bounce_time,
            )
            device.when_activated = self._handle_activated
            device.when_deactivated = self._handle_deactivated
            self._sensor = device
            self.status = f"gpiozero(gpio={self.config.pin})"

            # Sync initial pin state once on startup.
            initial = bool(device.is_active)
            changed = self.state.apply_flags({"door_open": initial})
            self._log(f"[HALL] Listening on GPIO {self.config.pin} (initial={yn(initial)})")
            if changed and self.on_flags_changed is not None:
                self.on_flags_changed(changed)
        except Exception as exc:
            self._sensor = None
            self.status = f"error({type(exc).__name__})"
            self._log(f"[HALL ERR] Failed to init GPIO {self.config.pin}: {exc}")
        return self.status

    def stop(self) -> None:
        """Detach callbacks and release the GPIO device."""
        if self._sensor is None:
            return
        try:
            self._sensor.when_activated = None
            self._sensor.when_deactivated = None
            self._sensor.close()
        except Exception as exc:
            self._log(f"[HALL ERR] Cleanup failed: {exc}")
        finally:
            self._sensor = None
            self.status = "stopped"

    def _handle_activated(self) -> None:
        self._dispatch_state(True)

    def _handle_deactivated(self) -> None:
        self._dispatch_state(False)

    def _dispatch_state(self, active: bool) -> None:
        call_from_thread = getattr(self.app, "call_from_thread", None)
        if callable(call_from_thread):
            try:
                call_from_thread(self._apply_on_ui_thread, active)
            except Exception:
                pass
        else:
            self._apply_on_ui_thread(active)

    def _apply_on_ui_thread(self, active: bool) -> None:
        changed = self.state.apply_flags({"door_open": active})
        if not changed:
            return
        self._log(f"[HALL] GPIO {self.config.pin} -> door_open={yn(active)}")
        if self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
