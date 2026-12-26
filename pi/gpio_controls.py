"""GPIO controls bridge for the app-running LED (GPIO 17) and shutdown button (GPIO 22)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

OnShutdownRequested = Callable[[], None]
OnControlsLog = Callable[[str], None]


@dataclass(frozen=True)
class ControlsConfig:
    """Configuration for the running status LED and hold-to-shutdown push button."""

    running_led_pin: int = 17  # BCM GPIO 17 (wire with 220-330 ohm resistor to GND)
    shutdown_pin: int = 22  # BCM GPIO 22 (wire button GPIO 22 <-> GND)
    shutdown_hold_sec: float = 2.0
    bounce_time: float = 0.05
    dry_run: bool = False


class ControlsBridge:
    """Drives the app-running LED and dispatches hold-to-shutdown requests to the UI thread."""

    def __init__(
        self,
        app: Any,
        config: ControlsConfig | None = None,
        on_shutdown_requested: OnShutdownRequested | None = None,
        on_log: OnControlsLog | None = None,
    ) -> None:
        self.app = app
        self.config = config or ControlsConfig()
        self.on_shutdown_requested = on_shutdown_requested
        self.on_log = on_log
        self._led: Any | None = None
        self._shutdown_btn: Any | None = None
        self._shutdown_triggered = False
        self.status: str = "disabled"

    def start(self) -> str:
        """Initialize the running LED (ON) and shutdown button, or fall back to dry-run."""
        if self._led is not None or self._shutdown_btn is not None:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            self._log(
                f"Dry-run enabled (led=GPIO {self.config.running_led_pin}, "
                f"shutdown=GPIO {self.config.shutdown_pin})"
            )
            return self.status

        try:
            from gpiozero import Button, LED  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"gpiozero unavailable ({exc}); running without GPIO")
            return self.status

        parts: list[str] = []
        try:
            led = LED(self.config.running_led_pin)
            led.on()
            self._led = led
            parts.append(f"led=GPIO {self.config.running_led_pin}")
        except Exception as exc:
            self._led = None
            parts.append(f"led=err({type(exc).__name__})")
            self._log(f"Failed to init running LED GPIO {self.config.running_led_pin}: {exc}")

        try:
            btn = Button(
                self.config.shutdown_pin,
                pull_up=True,
                bounce_time=self.config.bounce_time,
                hold_time=self.config.shutdown_hold_sec,
            )
            btn.when_held = self._handle_shutdown_held
            self._shutdown_btn = btn
            parts.append(
                f"shutdown=GPIO {self.config.shutdown_pin} ({self.config.shutdown_hold_sec:.1f}s hold)"
            )
        except Exception as exc:
            self._shutdown_btn = None
            parts.append(f"shutdown=err({type(exc).__name__})")
            self._log(f"Failed to init shutdown button GPIO {self.config.shutdown_pin}: {exc}")

        self.status = f"gpiozero({', '.join(parts)})"
        self._log(f"Ready ({', '.join(parts)})")
        return self.status

    def stop(self) -> None:
        """Turn off the running LED, detach callbacks, and release GPIO resources."""
        if self._led is not None:
            try:
                self._led.off()
                self._led.close()
            except Exception as exc:
                self._log(f"Running LED cleanup failed: {exc}")
            finally:
                self._led = None

        if self._shutdown_btn is not None:
            try:
                self._shutdown_btn.when_held = None
                self._shutdown_btn.close()
            except Exception as exc:
                self._log(f"Shutdown button cleanup failed: {exc}")
            finally:
                self._shutdown_btn = None

        self.status = "stopped"

    def _handle_shutdown_held(self) -> None:
        if self._shutdown_triggered:
            return
        self._shutdown_triggered = True
        call_from_thread = getattr(self.app, "call_from_thread", None)
        if callable(call_from_thread):
            try:
                call_from_thread(self._trigger_on_ui_thread)
            except Exception:
                pass
        else:
            self._trigger_on_ui_thread()

    def _trigger_on_ui_thread(self) -> None:
        self._log(
            f"Shutdown button GPIO {self.config.shutdown_pin} held "
            f"{self.config.shutdown_hold_sec:.1f}s -> powering off Pi"
        )
        if self.on_shutdown_requested is not None:
            self.on_shutdown_requested()

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
