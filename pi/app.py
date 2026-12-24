import asyncio
import os
from pathlib import Path
import signal
from typing import Any

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Static

from api_server import StateApiServer
from state import BoxState, FLAG_SPECS
from watchdog import StateWatchdog
from widgets.feed import AlertFeed
from widgets.flags import FlagRack


class PixelController:
    """NeoPixel strip controller with safe dry-run fallback."""

    def __init__(self, count: int = 8, pin: int = 18) -> None:
        self.count = count
        self.pin = pin
        self._strip: Any = None
        self.backend = "dry-run"

    def start(self) -> str:
        try:
            from rpi_ws281x import PixelStrip  # type: ignore

            strip = PixelStrip(self.count, self.pin, 800_000, 10, False, 64, 0)
            strip.begin()
            self._strip = strip
            self.backend = f"rpi_ws281x(gpio={self.pin})"
        except Exception as exc:
            self._strip = None
            self.backend = f"dry-run({type(exc).__name__})"
        return self.backend

    def apply_state(self, state: BoxState) -> str:
        flags = state.flags
        ringing = bool(flags.get("ringing", False))
        door_open = bool(flags.get("door_open", False))
        cochlear = bool(flags.get("cochlear", False))

        # Priority: ringing > door_open > subtle cochlear indicator > idle.
        if ringing:
            mode = "ALERT:RINGING"
            colors = [(255, 160, 0)] * self.count
        elif door_open:
            mode = "ALERT:DOOR"
            colors = [(255, 40, 0)] * self.count
        elif cochlear:
            mode = "COCHLEAR:ON"
            colors = [(0, 24, 32)] + [(0, 0, 0)] * max(0, self.count - 1)
        else:
            mode = "IDLE"
            colors = [(0, 0, 0)] * self.count

        if self._strip is not None:
            try:
                from rpi_ws281x import Color  # type: ignore

                for idx in range(self.count):
                    r, g, b = colors[idx]
                    self._strip.setPixelColor(idx, Color(r, g, b))
                self._strip.show()
            except Exception:
                pass

        return mode

    def stop(self) -> None:
        if self._strip is None:
            return
        try:
            from rpi_ws281x import Color  # type: ignore

            for idx in range(self.count):
                self._strip.setPixelColor(idx, Color(0, 0, 0))
            self._strip.show()
        except Exception:
            pass
        self._strip = None


class HallSensorBridge:
    """Optional GPIO 27 Hall-effect sensor wrapper with safe fallback."""

    def __init__(self, pin: int = 27) -> None:
        self.pin = pin
        self.status = "disabled"
        self._sensor: Any = None

    def start(self, on_change: Any) -> str:
        if os.environ.get("VANGOGH_DISABLE_HALL", "").lower() in ("1", "true", "yes"):
            self.status = "disabled(env)"
            return self.status
        try:
            from gpiozero import DigitalInputDevice  # type: ignore

            dev = DigitalInputDevice(self.pin, pull_up=True)
            dev.when_activated = lambda: on_change(True)
            dev.when_deactivated = lambda: on_change(False)
            self._sensor = dev
            self.status = f"gpiozero(gpio={self.pin})"
        except Exception as exc:
            self._sensor = None
            self.status = f"dry-run({type(exc).__name__})"
        return self.status

    def stop(self) -> None:
        if self._sensor is not None:
            try:
                self._sensor.close()
            except Exception:
                pass
            self._sensor = None


class VanGoghConsole(App):
    """Headless-friendly Textual TUI for Van Gogh Box."""

    CSS = """
    Screen {
        layout: vertical;
    }
    #banner {
        height: 3;
        padding: 0 2;
        content-align: left middle;
        background: $panel;
        border: tall $accent;
    }
    #main {
        height: 1fr;
    }
    #flags {
        width: 34;
        border: tall $primary;
    }
    #feed {
        width: 1fr;
        border: tall $secondary;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("c", "clear_alerts", "Clear Alerts"),
        ("r", "reset_transient", "Reset Alerts"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = BoxState()
        self.watchdog = StateWatchdog()
        self.pixels = PixelController(
            count=int(os.environ.get("VANGOGH_PIXEL_COUNT", "8")),
            pin=int(os.environ.get("VANGOGH_PIXEL_PIN", "18")),
        )
        self.hall = HallSensorBridge(
            pin=int(os.environ.get("VANGOGH_HALL_PIN", "27")),
        )
        self.api_host = os.environ.get("VANGOGH_API_HOST", "0.0.0.0")
        self.api_port = int(os.environ.get("VANGOGH_API_PORT", "8787"))
        self.api_key = os.environ.get("VANGOGH_API_KEY") or None
        self.api = StateApiServer(
            state=self.state,
            on_flags_changed=self._on_api_flags_changed,
            on_log=self._append_api_log,
            api_key=self.api_key,
        )
        self._shutting_down = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("VAN GOGH BOX  |  BOOTING", id="banner")
        with Horizontal(id="main"):
            with Vertical(id="flags"):
                yield FlagRack(id="flag-rack")
            with Vertical(id="feed"):
                yield AlertFeed(id="alert-feed")
        yield Footer()

    async def on_mount(self) -> None:
        pixel_status = self.pixels.start()
        hall_status = self.hall.start(self._on_hall_change)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, lambda: asyncio.create_task(self._shutdown()))
            except NotImplementedError:
                pass

        await self.api.start(host=self.api_host, port=self.api_port)

        feed = self.query_one("#alert-feed", AlertFeed)
        flags_tracked = ", ".join(spec.key for spec in FLAG_SPECS)
        auth_mode = "key-required" if self.api_key else "OPEN"
        feed.append_event("boot", f"Pixels: {pixel_status} | Hall: {hall_status}")
        feed.append_event(
            "api",
            f"Listening on {self.api_host}:{self.api_port} ({auth_mode}) | flags=[{flags_tracked}]",
        )

        self.set_interval(2.0, self._on_watchdog_tick)
        self._sync_ui_and_pixels()

    async def on_unmount(self) -> None:
        await self._shutdown()

    async def _shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        await self.api.stop()
        self.hall.stop()
        self.pixels.stop()

    def _append_api_log(self, message: str) -> None:
        feed = self.query_one("#alert-feed", AlertFeed)
        if message.startswith("[API:") and "]" in message:
            close_idx = message.index("]")
            source = message[5:close_idx]
            rest = message[close_idx + 1 :].lstrip()
            feed.append_event(f"api:{source}", rest)
        else:
            feed.append_event("api", message)

    def _on_hall_change(self, activated: bool) -> None:
        changed = self.state.apply_flags({"door_open": bool(activated)})
        if changed:
            if activated:
                self.watchdog.touch(["door_open"])
            self.call_from_thread(self._handle_local_change, "hall", changed)

    def _on_api_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        self._sync_ui_and_pixels()

    def _handle_local_change(self, source: str, changed: dict[str, bool]) -> None:
        summary = ", ".join(f"{k}={'YES' if v else 'NO'}" for k, v in changed.items())
        self.query_one("#alert-feed", AlertFeed).append_event(source, f"State -> {summary}")
        self._sync_ui_and_pixels()

    def _on_watchdog_tick(self) -> None:
        expired = self.watchdog.expire_stale(self.state)
        if expired:
            summary = ", ".join(f"{k}=NO(ttl)" for k in expired)
            self.query_one("#alert-feed", AlertFeed).append_event("watchdog", f"Expired {summary}")
            self._sync_ui_and_pixels()

    def _sync_ui_and_pixels(self) -> None:
        self.query_one("#flag-rack", FlagRack).sync_state(self.state)
        mode = self.pixels.apply_state(self.state)

        src = self.state.last_api_source or "none"
        banner_bits = [f"VAN GOGH BOX  |  {mode}", f"LAST:{src}"]
        for spec in FLAG_SPECS:
            val = "YES" if self.state.flags.get(spec.key, False) else "NO"
            banner_bits.append(f"{spec.label}={val}")
        self.query_one("#banner", Static).update("  |  ".join(banner_bits))

    def action_clear_alerts(self) -> None:
        self.query_one("#alert-feed", AlertFeed).clear()

    def action_reset_transient(self) -> None:
        patch = {
            spec.key: False
            for spec in FLAG_SPECS
            if spec.ttl_seconds is not None
        }
        changed = self.state.apply_flags(patch)
        if changed:
            summary = ", ".join(f"{k}=NO" for k in changed)
            self.query_one("#alert-feed", AlertFeed).append_event("ui", f"Cleared {summary}")
            self._sync_ui_and_pixels()


def main() -> None:
    env_file = Path("/etc/vangogh-box/env")
    if env_file.is_file() and os.geteuid() == 0:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))

    app = VanGoghConsole()
    app.run()


if __name__ == "__main__":
    main()
