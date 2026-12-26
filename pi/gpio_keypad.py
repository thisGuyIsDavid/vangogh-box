"""GPIO output bridge pulsing a PC817 optocoupler to trigger the keypad lock command."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

OnKeypadLog = Callable[[str], None]


@dataclass(frozen=True)
class KeypadConfig:
    """Configuration for the momentary keypad lock pulse output."""

    lock_pin: int = 13  # BCM GPIO 13 (default pull-down at boot -> PC817 stays OFF)
    pulse_sec: float = 0.15
    active_high: bool = True  # PC817 internal LED conducts when anode goes HIGH
    dry_run: bool = False


class KeypadBridge:
    """Sends momentary pulses to the keypad lock line without blocking the asyncio loop."""

    def __init__(
        self,
        config: KeypadConfig | None = None,
        on_log: OnKeypadLog | None = None,
    ) -> None:
        self.config = config or KeypadConfig()
        self.on_log = on_log
        self._lock_out: Any | None = None
        self._pulsing = False
        self.status: str = "disabled"

    def start(self) -> str:
        """Initialize the lock output pin safely OFF, or fall back to dry-run."""
        if self._lock_out is not None:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            self._log(
                f"Dry-run enabled (lock=GPIO {self.config.lock_pin}, "
                f"pulse={self.config.pulse_sec:.2f}s)"
            )
            return self.status

        try:
            from gpiozero import OutputDevice  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"gpiozero unavailable ({exc}); running without GPIO")
            return self.status

        try:
            self._lock_out = OutputDevice(
                self.config.lock_pin,
                active_high=self.config.active_high,
                initial_value=False,
            )
            polarity = "active-high" if self.config.active_high else "active-low"
            self.status = (
                f"gpiozero(lock=GPIO {self.config.lock_pin}, "
                f"pulse={self.config.pulse_sec:.2f}s, {polarity})"
            )
            self._log(f"Ready ({self.status})")
        except Exception as exc:
            self._lock_out = None
            self.status = f"error({type(exc).__name__})"
            self._log(f"Failed to init lock pin GPIO {self.config.lock_pin}: {exc}")
        return self.status

    async def pulse_lock(self) -> bool:
        """Emit a single momentary pulse on lock_pin. Returns False if a pulse is already running."""
        if self._pulsing:
            self._log("Lock pulse ignored (already pulsing)")
            return False
        self._pulsing = True
        try:
            if self._lock_out is not None:
                self._lock_out.on()
            self._log(
                f"Lock pulse ON (GPIO {self.config.lock_pin}, {self.config.pulse_sec:.2f}s)"
            )
            await asyncio.sleep(max(0.05, self.config.pulse_sec))
            if self._lock_out is not None:
                self._lock_out.off()
            self._log(f"Lock pulse OFF (GPIO {self.config.lock_pin})")
            return True
        except Exception as exc:
            if self._lock_out is not None:
                try:
                    self._lock_out.off()
                except Exception:
                    pass
            self._log(f"Lock pulse failed: {exc}")
            return False
        finally:
            self._pulsing = False

    def stop(self) -> None:
        """Ensure lock_pin is OFF and release the GPIO device."""
        if self._lock_out is not None:
            try:
                self._lock_out.off()
                self._lock_out.close()
            except Exception as exc:
                self._log(f"Lock pin cleanup failed: {exc}")
            finally:
                self._lock_out = None
        self._pulsing = False
        self.status = "stopped"

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
