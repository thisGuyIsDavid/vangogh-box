"""GPIO push-button bridge toggling BoxState.flags['in_meeting'] on the UI thread."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from state import BoxState, yn

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnMeetingLog = Callable[[str], None]


@dataclass(frozen=True)
class MeetingButtonConfig:
    """Configuration for the gpiozero in_meeting toggle push button."""

    pin: int = 4  # BCM GPIO 4 (wire button GPIO 4 <-> GND; disable w1-gpio overlay)
    pull_up: bool = True
    bounce_time: float = 0.05
    dry_run: bool = False


class MeetingButtonBridge:
    """Toggles BoxState.flags['in_meeting'] on each press of the physical button."""

    def __init__(
        self,
        app: Any,
        state: BoxState,
        config: MeetingButtonConfig | None = None,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnMeetingLog | None = None,
    ) -> None:
        self.app = app
        self.state = state
        self.config = config or MeetingButtonConfig()
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self._button: Any | None = None
        self.status: str = "disabled"

    def start(self) -> str:
        """Start listening on the configured GPIO pin, or fall back to dry-run."""
        if self._button is not None:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            self._log(f"Dry-run enabled on GPIO {self.config.pin}")
            return self.status

        try:
            from gpiozero import Button  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"gpiozero unavailable ({exc}); running without GPIO")
            return self.status

        try:
            button = Button(
                self.config.pin,
                pull_up=self.config.pull_up,
                bounce_time=self.config.bounce_time,
            )
            button.when_pressed = self._handle_pressed
            self._button = button
            self.status = f"gpiozero(gpio={self.config.pin})"
            self._log(f"Listening on GPIO {self.config.pin} (toggle in_meeting)")
        except Exception as exc:
            self._button = None
            self.status = f"error({type(exc).__name__})"
            self._log(f"Failed to init GPIO {self.config.pin}: {exc}")
        return self.status

    def stop(self) -> None:
        """Detach callbacks and release the GPIO button device."""
        if self._button is None:
            return
        try:
            self._button.when_pressed = None
            self._button.close()
        except Exception as exc:
            self._log(f"Cleanup failed: {exc}")
        finally:
            self._button = None
            self.status = "stopped"

    def _handle_pressed(self) -> None:
        call_from_thread = getattr(self.app, "call_from_thread", None)
        if callable(call_from_thread):
            try:
                call_from_thread(self._toggle_on_ui_thread)
            except Exception:
                pass
        else:
            self._toggle_on_ui_thread()

    def _toggle_on_ui_thread(self) -> None:
        new_value = not bool(self.state.flags.get("in_meeting", False))
        changed = self.state.apply_flags({"in_meeting": new_value})
        if not changed:
            return
        self._log(f"GPIO {self.config.pin} -> in_meeting={yn(new_value)}")
        if self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
