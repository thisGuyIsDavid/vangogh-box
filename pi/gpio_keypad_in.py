"""GPIO input bridge for optically isolated keypad-to-Pi pulse channels (PC817/PC847)."""

from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any

from state import BoxState, yn

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnKeypadInLog = Callable[[str], None]
OnSimpleAction = Callable[[], None]


@dataclass(frozen=True)
class KeypadInputConfig:
    """Configuration for the keypad-to-Pi pull-up pulse inputs."""

    dismiss_pin: int = 16      # Clear active reminder + unread notification alerts
    meeting_off_pin: int = 20  # Force in_meeting=False
    alive_pin: int = 19        # Proof-of-life activity pulse (for auto-lock)
    roger_pin: int | None = None  # Optional toggle roger flag (removed from default build)
    pull_up: bool = True
    bounce_time: float = 0.05
    alive_cooldown_sec: float = 1.0
    dry_run: bool = False


class KeypadInputBridge:
    """Listens to reversed-PC817 keypad pulse channels and dispatches to the main thread."""

    def __init__(
        self,
        app: Any,
        state: BoxState,
        config: KeypadInputConfig | None = None,
        on_flags_changed: OnFlagsChanged | None = None,
        on_dismiss: OnSimpleAction | None = None,
        on_alive: OnSimpleAction | None = None,
        on_log: OnKeypadInLog | None = None,
    ) -> None:
        self.app = app
        self.state = state
        self.config = config or KeypadInputConfig()
        self.on_flags_changed = on_flags_changed
        self.on_dismiss = on_dismiss
        self.on_alive = on_alive
        self.on_log = on_log
        self._buttons: dict[str, Any] = {}
        self.last_alive_mono: float | None = None
        self.status: str = "disabled"

    def start(self) -> str:
        """Start listening on all 4 configured GPIO pins, or fall back to dry-run."""
        if self._buttons:
            return self.status
        if self.config.dry_run:
            self.status = "disabled(env)"
            roger_desc = (
                f", roger=GPIO {self.config.roger_pin}" if self.config.roger_pin is not None else ""
            )
            self._log(
                f"Dry-run enabled (dismiss=GPIO {self.config.dismiss_pin}, "
                f"meeting_off=GPIO {self.config.meeting_off_pin}, "
                f"alive=GPIO {self.config.alive_pin}{roger_desc})"
            )
            return self.status

        try:
            from gpiozero import Button  # type: ignore[import-not-found]
        except Exception as exc:
            self.status = f"dry-run({type(exc).__name__})"
            self._log(f"gpiozero unavailable ({exc}); running without GPIO")
            return self.status

        channels: list[tuple[str, int, Callable[[], None]]] = [
            ("dismiss", self.config.dismiss_pin, self._on_dismiss_pressed),
            ("meeting_off", self.config.meeting_off_pin, self._on_meeting_off_pressed),
            ("alive", self.config.alive_pin, self._on_alive_pressed),
        ]
        if self.config.roger_pin is not None:
            channels.append(("roger", self.config.roger_pin, self._on_roger_pressed))
        parts: list[str] = []
        for name, pin, handler in channels:
            try:
                btn = Button(
                    pin,
                    pull_up=self.config.pull_up,
                    bounce_time=self.config.bounce_time,
                )
                btn.when_pressed = lambda h=handler: self._dispatch(h)
                self._buttons[name] = btn
                parts.append(f"{name}=GPIO {pin}")
            except Exception as exc:
                parts.append(f"{name}=err({type(exc).__name__})")
                self._log(f"Failed to init {name} on GPIO {pin}: {exc}")

        self.status = f"gpiozero({', '.join(parts)})" if parts else "error(no-pins)"
        self._log(f"Listening ({', '.join(parts)})")
        return self.status

    def stop(self) -> None:
        """Detach callbacks and release all initialized GPIO button devices."""
        for name, btn in list(self._buttons.items()):
            try:
                btn.when_pressed = None
                btn.close()
            except Exception as exc:
                self._log(f"Cleanup failed for {name}: {exc}")
        self._buttons.clear()
        self.status = "stopped"

    def _dispatch(self, fn: Callable[[], None]) -> None:
        call_from_thread = getattr(self.app, "call_from_thread", None)
        if callable(call_from_thread):
            try:
                call_from_thread(fn)
            except Exception:
                pass
        else:
            fn()

    def _on_dismiss_pressed(self) -> None:
        self._log(f"GPIO {self.config.dismiss_pin} -> dismiss reminder/alerts")
        if self.on_dismiss is not None:
            self.on_dismiss()
            return
        changed: dict[str, bool] = {}
        if self.state.flags.get("reminder") or self.state.active_reminder is not None:
            self.state.active_reminder = None
            changed.update(self.state.apply_flags({"reminder": False}))
        changed.update(self.state.clear_notifications())
        if changed and self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _on_meeting_off_pressed(self) -> None:
        if not self.state.flags.get("in_meeting", False):
            return
        changed = self.state.apply_flags({"in_meeting": False})
        if not changed:
            return
        self._log(f"GPIO {self.config.meeting_off_pin} -> in_meeting=NO")
        if self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _on_alive_pressed(self) -> None:
        now = time.monotonic()
        if (
            self.last_alive_mono is not None
            and (now - self.last_alive_mono) < self.config.alive_cooldown_sec
        ):
            return
        self.last_alive_mono = now
        self._log(f"GPIO {self.config.alive_pin} -> proof-of-life")
        if self.on_alive is not None:
            self.on_alive()

    def _on_roger_pressed(self) -> None:
        new_value = not bool(self.state.flags.get("roger", False))
        changed = self.state.apply_flags({"roger": new_value})
        if not changed:
            return
        self._log(f"GPIO {self.config.roger_pin} -> roger={yn(new_value)}")
        if self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
