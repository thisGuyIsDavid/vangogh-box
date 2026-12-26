"""GPIO output bridge driving the 2-relay hobby board from BoxState flags."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from state import BoxState, yn

OnRelayLog = Callable[[str], None]


@dataclass(frozen=True)
class RelayConfig:
    """Configuration for the Pi-controlled 2-relay hobby board."""

    roger_pin: int = 5  # BCM GPIO 5 (default pull-up at boot -> safe OFF for active-low)
    aux_pin: int = 6  # BCM GPIO 6 (default pull-up at boot -> safe OFF for active-low)
    active_high: bool = False  # Match the board jumper (False = active-low)
    dry_run: bool = False


class RelayBridge:
    """Drives Relay 1 (Roger base power) from 'cochlear' and Relay 2 from 'aux_relay'."""

    def __init__(
        self,
        state: BoxState,
        config: RelayConfig | None = None,
        on_log: OnRelayLog | None = None,
    ) -> None:
        self.state = state
        self.config = config or RelayConfig()
        self.on_log = on_log
        self._roger: Any | None = None
        self._aux: Any | None = None
        self._last_roger: bool | None = None
        self._last_aux: bool | None = None
        self.status: str = "disabled"

    def start(self) -> str:
        """Initialize both relay output pins and sync initial state, or fall back to dry-run."""
        if self._roger is not None or self._aux is not None:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            polarity = "active-high" if self.config.active_high else "active-low"
            self._log(
                f"Dry-run enabled (roger=GPIO {self.config.roger_pin}, "
                f"aux=GPIO {self.config.aux_pin}, {polarity})"
            )
            self.sync_state()
            return self.status

        try:
            from gpiozero import OutputDevice  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"gpiozero unavailable ({exc}); running without GPIO")
            self.sync_state()
            return self.status

        parts: list[str] = []
        polarity = "active-high" if self.config.active_high else "active-low"
        try:
            self._roger = OutputDevice(
                self.config.roger_pin,
                active_high=self.config.active_high,
                initial_value=bool(self.state.flags.get("cochlear", False)),
            )
            parts.append(f"roger=GPIO {self.config.roger_pin}")
        except Exception as exc:
            self._roger = None
            parts.append(f"roger=err({type(exc).__name__})")
            self._log(f"Failed to init Roger relay GPIO {self.config.roger_pin}: {exc}")

        try:
            self._aux = OutputDevice(
                self.config.aux_pin,
                active_high=self.config.active_high,
                initial_value=bool(self.state.flags.get("aux_relay", False)),
            )
            parts.append(f"aux=GPIO {self.config.aux_pin}")
        except Exception as exc:
            self._aux = None
            parts.append(f"aux=err({type(exc).__name__})")
            self._log(f"Failed to init aux relay GPIO {self.config.aux_pin}: {exc}")

        self.status = f"gpiozero({', '.join(parts)}, {polarity})"
        self._log(f"Ready ({', '.join(parts)}, {polarity})")
        self._last_roger = bool(self.state.flags.get("cochlear", False))
        self._last_aux = bool(self.state.flags.get("aux_relay", False))
        return self.status

    def sync_state(self) -> None:
        """Apply current BoxState flags to both relay channels when changed."""
        roger_on = bool(self.state.flags.get("cochlear", False))
        if roger_on != self._last_roger:
            self._last_roger = roger_on
            if self._roger is not None:
                try:
                    self._roger.on() if roger_on else self._roger.off()
                except Exception as exc:
                    self._log(f"Roger relay write failed: {exc}")
            self._log(f"Roger relay (GPIO {self.config.roger_pin}) -> {yn(roger_on)}")

        aux_on = bool(self.state.flags.get("aux_relay", False))
        if aux_on != self._last_aux:
            self._last_aux = aux_on
            if self._aux is not None:
                try:
                    self._aux.on() if aux_on else self._aux.off()
                except Exception as exc:
                    self._log(f"Aux relay write failed: {exc}")
            self._log(f"Aux relay (GPIO {self.config.aux_pin}) -> {yn(aux_on)}")

    def stop(self) -> None:
        """Turn both relays OFF and release GPIO output devices."""
        if self._roger is not None:
            try:
                self._roger.off()
                self._roger.close()
            except Exception as exc:
                self._log(f"Roger relay cleanup failed: {exc}")
            finally:
                self._roger = None

        if self._aux is not None:
            try:
                self._aux.off()
                self._aux.close()
            except Exception as exc:
                self._log(f"Aux relay cleanup failed: {exc}")
            finally:
                self._aux = None

        self._last_roger = None
        self._last_aux = None
        self.status = "stopped"

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
