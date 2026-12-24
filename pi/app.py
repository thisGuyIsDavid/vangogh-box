import asyncio
import os

from textual.app import App, ComposeResult
from textual.widgets import Footer, Header, Static

from api_server import StateApiServer
from gpio_hall import HallConfig, HallSensorBridge
from pixels import PixelConfig, PixelController
from serial_xiao import DEFAULT_XIAO_PORT, XiaoSerialReader
from state import BoxState, yn
from watchdog import StateWatchdog
from widgets import AlertFeed, FlagRack


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class VanGoghConsole(App):
    CSS = """
    Screen { background: #000000; color: #33ff33; }
    Header, Footer { background: #001a00; color: #33ff33; }
    #banner { padding: 0 1; border: solid #33ff33; height: 3; content-align: left middle; }
    #banner.ringing { background: #331100; color: #ffcc00; border: solid #ffcc00; }
    #rack { height: 1fr; border: solid #33ff33; }
    #feed { height: 11; border: solid #33ff33; }
    """

    BINDINGS = [
        ("a", "ack_ring", "Ack Ring"),
        ("l", "toggle_lock", "Toggle Lock"),
        ("r", "toggle_roger", "Toggle Roger"),
        ("q", "quit", "Quit"),
    ]

    def __init__(
        self,
        serial_port: str = DEFAULT_XIAO_PORT,
        api_host: str = "0.0.0.0",
        api_port: int = 8787,
        api_key: str | None = None,
        pixel_config: PixelConfig | None = None,
        hall_config: HallConfig | None = None,
    ) -> None:
        super().__init__()
        self.serial_port = serial_port
        self.api_host = api_host
        self.api_port = api_port
        self.api_key = api_key

        self.state = BoxState()
        self.watchdog = StateWatchdog(
            state=self.state,
            stale_after=3.5,
            clear_ble_on_stale=True,
            flag_ttls={"ringing": 30.0},
            on_flags_changed=self._on_flags_changed,
            on_log=self._append_log,
        )
        self.serial_reader = XiaoSerialReader(
            state=self.state,
            port=self.serial_port,
            on_flags_changed=self._on_flags_changed,
            on_log=self._append_log,
        )
        self.api_server = StateApiServer(
            state=self.state,
            on_flags_changed=self._on_flags_changed,
            on_log=self._append_log,
            api_key=self.api_key,
        )
        self.pixels = PixelController(
            state=self.state,
            config=pixel_config or PixelConfig(),
            on_log=self._append_log,
        )
        self.hall = HallSensorBridge(
            app=self,
            state=self.state,
            config=hall_config or HallConfig(),
            on_flags_changed=self._on_flags_changed,
            on_log=self._append_log,
        )

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("STANDBY | WAITING FOR XIAO", id="banner")
        yield FlagRack(id="rack")
        yield AlertFeed(id="feed")
        yield Footer()

    async def on_mount(self) -> None:
        self.query_one("#rack", FlagRack).init_rows(self.state)
        self._sync_ui()

        self.hall.start()
        self.pixels.start()
        self.serial_reader.start()
        self.watchdog.start()
        await self.api_server.start(host=self.api_host, port=self.api_port)
        self._append_log(f"[APP] HTTP API listening on {self.api_host}:{self.api_port}")

    async def on_unmount(self) -> None:
        self.hall.stop()
        await asyncio.gather(
            self.pixels.stop(),
            self.serial_reader.stop(),
            self.watchdog.stop(),
            self.api_server.stop(),
            return_exceptions=True,
        )

    def _on_flags_changed(self, changed: dict[str, bool]) -> None:
        self.watchdog.sync_flags(changed)
        self.pixels.notify_flags_changed(changed)
        self._sync_ui()

    def _append_log(self, message: str) -> None:
        self.query_one("#feed", AlertFeed).append_line(message)

    def _sync_ui(self) -> None:
        self.query_one("#rack", FlagRack).sync(self.state)

        banner = self.query_one("#banner", Static)
        if self.state.ringing:
            banner.add_class("ringing")
            banner.update("INCOMING CALL | PRESS [A] TO ACK")
        else:
            banner.remove_class("ringing")
            usb = "USB:YES" if self.state.serial_alive else "USB:NO"
            ble = "BLE:YES" if self.state.ble_connected else "BLE:NO"
            roger = "ROGER:YES" if self.state.roger_cmd else "ROGER:NO"
            hall = "HALL:YES" if self.state.hall_field else "HALL:NO"
            banner.update(f"VAN GOGH BOX | {usb} | {ble} | {roger} | {hall}")

    def action_ack_ring(self) -> None:
        changed = self.state.apply_flags({"ringing": False})
        self._append_log("[UI] Call alert acknowledged")
        self._on_flags_changed(changed or {"ringing": False})

    def action_toggle_lock(self) -> None:
        next_val = not self.state.auto_lock_armed
        changed = self.state.apply_flags({"auto_lock_armed": next_val})
        self._append_log(f"[UI] auto_lock_armed -> {yn(next_val)}")
        self._on_flags_changed(changed)

    def action_toggle_roger(self) -> None:
        next_val = not self.state.roger_cmd
        changed = self.state.apply_flags({"roger_cmd": next_val})
        self._append_log(f"[UI] roger_cmd -> {yn(next_val)}")
        self._on_flags_changed(changed)


def main() -> None:
    serial_port = os.environ.get("VANGOGH_XIAO_PORT", DEFAULT_XIAO_PORT)
    api_host = os.environ.get("VANGOGH_API_HOST", "0.0.0.0")
    api_port = int(os.environ.get("VANGOGH_API_PORT", "8787"))
    api_key = os.environ.get("VANGOGH_API_KEY") or None

    pixel_config = PixelConfig(
        pin=int(os.environ.get("VANGOGH_PIXEL_PIN", "18")),
        count=int(os.environ.get("VANGOGH_PIXEL_COUNT", "8")),
        brightness=int(os.environ.get("VANGOGH_PIXEL_BRIGHTNESS", "64")),
        dry_run=_env_bool("VANGOGH_PIXELS_DRY_RUN", False),
    )
    hall_config = HallConfig(
        pin=int(os.environ.get("VANGOGH_HALL_PIN", "27")),
        pull_up=_env_bool("VANGOGH_HALL_PULL_UP", True),
        bounce_time=float(os.environ.get("VANGOGH_HALL_BOUNCE", "0.05")),
        dry_run=_env_bool("VANGOGH_HALL_DRY_RUN", False),
    )

    VanGoghConsole(
        serial_port=serial_port,
        api_host=api_host,
        api_port=api_port,
        api_key=api_key,
        pixel_config=pixel_config,
        hall_config=hall_config,
    ).run()


if __name__ == "__main__":
    main()
