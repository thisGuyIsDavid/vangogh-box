import asyncio
from dataclasses import dataclass
from datetime import datetime
import json
import time
import serial_asyncio
from textual.app import App, ComposeResult
from textual.widgets import DataTable, Footer, Header, RichLog, Static


USB_DEVICE = 'usb-Seeed_Seeed_XIAO_nRF52840_Sense_C741E43E1BE6F237-if00'
XIAO_PORT = f'/dev/serial/by-id/{USB_DEVICE}'  # Or /dev/tty-xiao-ancs if you use a udev symlink
BAUD = 115200
STALE_AFTER = 3.5


@dataclass
class BoxState:
    serial_alive: bool = False
    ble_connected: bool = False
    ringing: bool = False
    roger_cmd: bool = False
    hall_field: bool = False
    auto_lock_armed: bool = True
    last_heartbeat: float = 0.0
    last_seen_str: str = "--:--:--"


def yn(value: bool) -> str:
    return "YES" if value else "NO"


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
        ("q", "quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = BoxState()
        self._reader_task: asyncio.Task | None = None

        self._col_keys: dict[str, object] = {}

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("STANDBY | WAITING FOR XIAO", id="banner")
        yield DataTable(id="rack")
        yield RichLog(id="feed", highlight=False, markup=False)
        yield Footer()

    def on_mount(self) -> None:
        rack = self.query_one("#rack", DataTable)
        flag_col, state_col, updated_col = rack.add_columns("FLAG", "STATE", "UPDATED")
        self._col_keys = {
            "FLAG": flag_col,
            "STATE": state_col,
            "UPDATED": updated_col,
        }
        for key in (
            "serial_alive",
            "ble_connected",
            "ringing",
            "roger_cmd",
            "hall_field",
            "auto_lock_armed",
        ):
            rack.add_row(key.upper(), "NO", "--:--:--", key=key)

        self._sync_ui()
        self._reader_task = asyncio.create_task(self._xiao_serial_loop())
        self.set_interval(1.0, self._watchdog_tick)

    async def on_unmount(self) -> None:
        if self._reader_task:
            self._reader_task.cancel()

    async def _xiao_serial_loop(self) -> None:
        feed = self.query_one("#feed", RichLog)
        while True:
            try:
                reader, _ = await serial_asyncio.open_serial_connection(
                    url=XIAO_PORT, baudrate=BAUD
                )
                self.state.serial_alive = True
                self._log("USB serial connected to XIAO")
                self._sync_ui()

                while True:
                    raw = await reader.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    self._handle_line(line)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                self.state.serial_alive = False
                self._sync_ui()
                feed.write(f"[SERIAL] {exc} (retrying in 1.5s)")
                await asyncio.sleep(1.5)

    def _handle_line(self, line: str) -> None:
        now = time.monotonic()
        ts = datetime.now().strftime("%H:%M:%S")
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            self._log(f"[RAW] {line}")
            return

        msg_type = payload.get("type")
        msg = payload.get("message") if isinstance(payload.get("message"), dict) else {}

        self.state.serial_alive = True
        self.state.last_heartbeat = now
        self.state.last_seen_str = ts

        if msg_type == "status":
            status = msg.get("status", "")
            prev_ble = self.state.ble_connected
            self.state.ble_connected = status == "CONNECTED"
            if self.state.ble_connected != prev_ble:
                self._log(f"BLE status -> {status or 'UNKNOWN'}")
                # Hook: future proximity auto-lock debounce lives here
        elif msg_type == "notification":
            category_id = msg.get("category_id")
            category = msg.get("category", "")
            app_id = msg.get("app_id", "")
            title = msg.get("title", "")
            is_call = category_id in (1, 12) or category in ("Incoming Call", "Missed Call")
            if is_call:
                self.state.ringing = True
            self._log(f"[{app_id or category}] {title}")

        self._sync_ui()

    def _watchdog_tick(self) -> None:
        if self.state.serial_alive and self.state.last_heartbeat:
            if time.monotonic() - self.state.last_heartbeat > STALE_AFTER:
                self.state.serial_alive = False
                self.state.ble_connected = False
                self._log("XIAO heartbeat timed out -> serial_alive=NO")
        self._sync_ui()

    def _sync_ui(self) -> None:
        rack = self.query_one("#rack", DataTable)
        ts = self.state.last_seen_str
        mapping = {
            "serial_alive": self.state.serial_alive,
            "ble_connected": self.state.ble_connected,
            "ringing": self.state.ringing,
            "roger_cmd": self.state.roger_cmd,
            "hall_field": self.state.hall_field,
            "auto_lock_armed": self.state.auto_lock_armed,
        }
        for key, val in mapping.items():
            rack.update_cell(key, self._col_keys["STATE"], yn(val))
            rack.update_cell(key, self._col_keys["UPDATED"], ts)

    def _log(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.query_one("#feed", RichLog).write(f"[{ts}] {text}")

    def action_ack_ring(self) -> None:
        self.state.ringing = False
        self._log("Call alert acknowledged")
        self._sync_ui()

    def action_toggle_lock(self) -> None:
        self.state.auto_lock_armed = not self.state.auto_lock_armed
        self._log(f"auto_lock_armed -> {yn(self.state.auto_lock_armed)}")
        self._sync_ui()


if __name__ == "__main__":
    VanGoghConsole().run()
