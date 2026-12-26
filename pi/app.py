"""Textual TUI console entrypoint for Van Gogh Box."""

import asyncio
import os
from pathlib import Path
import signal
import subprocess
import threading
from typing import Any

from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import Footer, Header, Static

from ancs_bluez import BluezAncsReader, BluezConfig
from api_server import StateApiServer
from gpio_controls import ControlsBridge, ControlsConfig
from gpio_hall import HallConfig, HallSensorBridge
from gpio_keypad import KeypadBridge, KeypadConfig
from gpio_meeting import MeetingButtonBridge, MeetingButtonConfig
from gpio_relays import RelayBridge, RelayConfig
from pixels import PixelConfig, PixelController
from reminders import ReminderScheduler
from serial_xiao import XiaoSerialReader
from state import BoxState, FLAG_SPECS, NOTIFICATION_KEYS, yn
from watchdog import StateWatchdog
from widgets import AlertFeed, CountBar, FlagRack, PreviewBox, ReminderBox


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


class VanGoghConsole(App):
    """Headless-friendly Textual TUI coordinating API, serial, GPIO, pixels, and watchdog."""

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
    #banner.mode-ringing {
        background: #5c1010;
        border: tall #ff3b30;
        color: #fff5f5;
    }
    #banner.mode-coffee {
        background: #4d2600;
        border: tall #ff8c00;
        color: #fff7ed;
    }
    #banner.mode-meeting {
        background: #3b0764;
        border: tall #a855f7;
        color: #faf5ff;
    }
    #banner.mode-reminder {
        background: #0c4a6e;
        border: tall #38bdf8;
        color: #f0f9ff;
    }
    #banner.mode-cochlear {
        background: #083344;
        border: tall #22d3ee;
        color: #ecfeff;
    }
    #banner.mode-connected {
        background: #0b3b1e;
        border: tall #22c55e;
        color: #f0fdf4;
    }
    #banner.mode-serial {
        background: #423104;
        border: tall #eab308;
        color: #fefce8;
    }
    #banner.mode-standby {
        background: $panel;
        border: tall #52525b;
        color: #a1a1aa;
    }
    #main {
        height: 1fr;
    }
    #left {
        width: 38;
    }
    #flags {
        height: 1fr;
        border: tall $primary;
    }
    #right {
        width: 1fr;
    }
    #previews {
        height: 1fr;
        min-height: 7;
        border: tall $accent;
    }
    #feed {
        height: 1fr;
        border: tall $secondary;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("c", "clear_alerts", "Clear Alerts"),
        ("r", "reset_transient", "Reset Alerts"),
        ("a", "ack_reminder", "Ack Reminder"),
        ("u", "clear_notifications", "Clear Unread"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.state = BoxState()
        self.watchdog = StateWatchdog()
        self.reminders = ReminderScheduler()

        self.pixels = PixelController(
            state=self.state,
            config=PixelConfig(
                count=_env_int("VANGOGH_PIXEL_COUNT", 8),
                pin=_env_int("VANGOGH_PIXEL_PIN", 18),
            ),
            on_log=lambda msg: self._append_log("pixels", msg),
        )
        self.hall = HallSensorBridge(
            app=self,
            state=self.state,
            config=HallConfig(
                pin=_env_int("VANGOGH_HALL_PIN", 27),
                dry_run=_env_bool("VANGOGH_DISABLE_HALL", False),
            ),
            on_flags_changed=self._on_hall_flags_changed,
            on_log=lambda msg: self._append_log("hall", msg),
        )
        self.meeting_btn = MeetingButtonBridge(
            app=self,
            state=self.state,
            config=MeetingButtonConfig(
                pin=_env_int("VANGOGH_MEETING_PIN", 4),
                dry_run=_env_bool("VANGOGH_DISABLE_MEETING", False),
            ),
            on_flags_changed=self._on_meeting_flags_changed,
            on_log=lambda msg: self._append_log("meeting", msg),
        )
        self.controls = ControlsBridge(
            app=self,
            config=ControlsConfig(
                running_led_pin=_env_int("VANGOGH_RUNNING_LED_PIN", 17),
                shutdown_pin=_env_int("VANGOGH_SHUTDOWN_PIN", 22),
                shutdown_hold_sec=_env_float("VANGOGH_SHUTDOWN_HOLD_SEC", 2.0),
                dry_run=_env_bool("VANGOGH_DISABLE_CONTROLS", False),
            ),
            on_shutdown_requested=self._request_poweroff_shutdown,
            on_log=lambda msg: self._append_log("gpio", msg),
        )
        self.relays = RelayBridge(
            state=self.state,
            config=RelayConfig(
                roger_pin=_env_int("VANGOGH_ROGER_RELAY_PIN", 5),
                aux_pin=_env_int("VANGOGH_AUX_RELAY_PIN", 6),
                active_high=_env_bool("VANGOGH_RELAY_ACTIVE_HIGH", False),
                dry_run=_env_bool("VANGOGH_DISABLE_RELAYS", False),
            ),
            on_log=lambda msg: self._append_log("relays", msg),
        )
        self.keypad = KeypadBridge(
            config=KeypadConfig(
                lock_pin=_env_int("VANGOGH_LOCK_PIN", 13),
                pulse_sec=_env_float("VANGOGH_LOCK_PULSE_SEC", 0.15),
                dry_run=_env_bool("VANGOGH_DISABLE_KEYPAD", False),
            ),
            on_log=lambda msg: self._append_log("keypad", msg),
        )

        self.api_host = os.environ.get("VANGOGH_API_HOST", "0.0.0.0").strip() or "0.0.0.0"
        self.api_port = _env_int("VANGOGH_API_PORT", 8787)
        self.api_key = os.environ.get("VANGOGH_API_KEY") or None
        self.api = StateApiServer(
            state=self.state,
            on_flags_changed=self._on_api_flags_changed,
            on_log=self._append_api_log,
            api_key=self.api_key,
            on_lock_action=self.keypad.pulse_lock,
            get_mode=lambda: self.pixels.current_mode,
        )

        self.ancs_backend = (
            os.environ.get("VANGOGH_ANCS_BACKEND", "xiao").strip().lower() or "xiao"
        )
        self.xiao_port = os.environ.get("VANGOGH_XIAO_PORT") or None
        if self.ancs_backend == "bluez":
            self.ancs: XiaoSerialReader | BluezAncsReader = BluezAncsReader(
                state=self.state,
                config=BluezConfig(
                    adapter=os.environ.get("VANGOGH_BLE_ADAPTER", "hci0").strip() or "hci0",
                    device_name=os.environ.get("VANGOGH_BLE_NAME", "VanGogh-Box").strip()
                    or "VanGogh-Box",
                    target_mac=os.environ.get("VANGOGH_BLE_MAC") or None,
                ),
                on_flags_changed=self._on_ancs_flags_changed,
                on_log=lambda msg: self._append_log("bluez", msg),
                on_heartbeat=lambda: self.api.broadcast_state(),
            )
        else:
            self.ancs_backend = "xiao"
            xiao_kwargs: dict[str, Any] = {
                "state": self.state,
                "on_flags_changed": self._on_ancs_flags_changed,
                "on_log": lambda msg: self._append_log("xiao", msg),
            }
            if self.xiao_port:
                xiao_kwargs["port"] = self.xiao_port
            self.ancs = XiaoSerialReader(**xiao_kwargs)

        self._main_thread_id: int | None = None
        self._shutting_down = False
        self._poweroff_on_exit = False
        self._shutdown_task: asyncio.Task[None] | None = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("VAN GOGH BOX  |  BOOTING", id="banner")
        yield CountBar(id="count-bar")
        with Horizontal(id="main"):
            with Vertical(id="left"):
                yield ReminderBox(id="reminder-box")
                with Vertical(id="flags"):
                    yield FlagRack(id="flag-rack")
            with Vertical(id="right"):
                with Vertical(id="previews"):
                    yield PreviewBox(id="preview-box")
                with Vertical(id="feed"):
                    yield AlertFeed(id="alert-feed")
        yield Footer()

    async def on_mount(self) -> None:
        self._main_thread_id = threading.get_ident()
        self.pixels.start()
        self.ancs.start()
        hall_status = self.hall.start()
        meeting_status = self.meeting_btn.start()
        controls_status = self.controls.start()
        relays_status = self.relays.start()
        keypad_status = self.keypad.start()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._request_signal_shutdown)
            except NotImplementedError:
                pass

        try:
            await self.api.start(host=self.api_host, port=self.api_port)
        except Exception as exc:
            self._write_feed_event("api-err", f"Bind failed {self.api_host}:{self.api_port}: {exc}")
            await self._shutdown_and_exit()
            return

        flags_tracked = ", ".join(spec.key for spec in FLAG_SPECS)
        auth_mode = "key-required" if self.api_key else "OPEN"
        self._write_feed_event(
            "boot",
            f"ANCS: {self.ancs_backend} | Pixels: {self.pixels.backend} | Hall: {hall_status} | "
            f"Meeting: {meeting_status} | Controls: {controls_status} | "
            f"Relays: {relays_status} | Keypad: {keypad_status}",
        )
        self._write_feed_event(
            "api",
            f"Listening on {self.api_host}:{self.api_port} ({auth_mode}) | flags=[{flags_tracked}]",
        )

        self.set_interval(2.0, self._on_watchdog_tick)
        self._sync_ui_and_pixels()

    def _safe_feed(self) -> AlertFeed | None:
        try:
            return self.query_one("#alert-feed", AlertFeed)
        except NoMatches:
            return None

    def _request_signal_shutdown(self) -> None:
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = asyncio.create_task(self._shutdown_and_exit())

    def _request_poweroff_shutdown(self) -> None:
        self._poweroff_on_exit = True
        self._request_signal_shutdown()

    async def _shutdown_and_exit(self) -> None:
        await self._shutdown()
        self.exit()

    async def on_unmount(self) -> None:
        await self._shutdown()

    async def _shutdown(self) -> None:
        if self._shutting_down:
            return
        self._shutting_down = True
        await self.api.stop()
        await self.ancs.stop()
        self.hall.stop()
        self.meeting_btn.stop()
        self.keypad.stop()
        self.relays.stop()
        self.controls.stop()
        await self.pixels.stop()

    def _write_feed_event(self, source: str, message: str) -> None:
        feed = self._safe_feed()
        if feed is not None:
            feed.append_event(source, message)
        self.api.broadcast_event(source, message)

    def _append_log(self, source: str, message: str) -> None:
        if self._main_thread_id is not None and threading.get_ident() != self._main_thread_id:
            try:
                self.call_from_thread(self._write_feed_event, source, message)
            except Exception:
                pass
        else:
            self._write_feed_event(source, message)

    def _append_api_log(self, message: str) -> None:
        if message.startswith("[API:") and "]" in message:
            close_idx = message.index("]")
            source = f"api:{message[5:close_idx]}"
            rest = message[close_idx + 1 :].lstrip()
        else:
            source = "api"
            rest = message
        self._append_log(source, rest)

    def _on_api_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        self._sync_ui_and_pixels(changed)

    def _on_ancs_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        if self._main_thread_id is not None and threading.get_ident() != self._main_thread_id:
            try:
                self.call_from_thread(self._handle_local_change, self.ancs_backend, changed)
            except Exception:
                pass
        else:
            self._handle_local_change(self.ancs_backend, changed)

    def _on_hall_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        self._sync_ui_and_pixels(changed)

    def _on_meeting_flags_changed(self, changed: dict[str, bool]) -> None:
        self._sync_ui_and_pixels(changed)

    def _handle_local_change(self, source: str, changed: dict[str, bool]) -> None:
        summary = ", ".join(f"{k}={yn(v)}" for k, v in changed.items())
        self._write_feed_event(source, f"State -> {summary}")
        self._sync_ui_and_pixels(changed)

    def _on_watchdog_tick(self) -> None:
        if self._shutting_down:
            return
        sync_needed = False
        changed_map: dict[str, bool] = {}

        expired = self.watchdog.expire_stale(self.state)
        if expired:
            summary = ", ".join(f"{k}=NO(ttl)" for k in expired)
            self._write_feed_event("watchdog", f"Expired {summary}")
            changed_map.update(expired)
            sync_needed = True

        due_reminders = self.reminders.tick()
        if due_reminders:
            latest = due_reminders[-1]
            self.state.active_reminder = latest.message
            rem_changed = self.state.apply_flags({"reminder": True})
            self.watchdog.touch(["reminder"])
            for spec in due_reminders:
                self._write_feed_event("reminder", spec.message)
            changed_map.update(rem_changed)
            sync_needed = True

        if sync_needed:
            self._sync_ui_and_pixels(changed_map)

    def _sync_ui_and_pixels(self, changed: dict[str, bool] | None = None) -> None:
        if self._shutting_down:
            return
        try:
            self.query_one("#count-bar", CountBar).sync_state(self.state)
        except NoMatches:
            pass
        try:
            self.query_one("#reminder-box", ReminderBox).sync_state(self.state)
        except NoMatches:
            pass
        try:
            self.query_one("#flag-rack", FlagRack).sync_state(self.state)
        except NoMatches:
            pass
        try:
            self.query_one("#preview-box", PreviewBox).sync_state(self.state)
        except NoMatches:
            pass

        self.relays.sync_state()
        self.pixels.notify_flags_changed(changed)
        mode = self.pixels.current_mode
        self.api.broadcast_state()

        src = self.state.last_api_source or "none"
        banner_bits = [f"VAN GOGH BOX  |  {mode}", f"LAST:{src}"]
        for spec in FLAG_SPECS:
            if spec.key in NOTIFICATION_KEYS:
                continue
            val = yn(bool(self.state.flags.get(spec.key, False)))
            banner_bits.append(f"{spec.label}={val}")
        mode_classes = {
            "ALERT:RINGING": "mode-ringing",
            "ALERT:COFFEE": "mode-coffee",
            "IN:MEETING": "mode-meeting",
            "REMINDER": "mode-reminder",
            "COCHLEAR:ON": "mode-cochlear",
            "CONNECTED": "mode-connected",
            "SERIAL:ONLY": "mode-serial",
            "STANDBY": "mode-standby",
        }
        try:
            banner = self.query_one("#banner", Static)
            for cls in mode_classes.values():
                banner.remove_class(cls)
            banner.add_class(mode_classes.get(mode, "mode-standby"))
            banner.update("  |  ".join(banner_bits))
        except NoMatches:
            pass

    def action_clear_alerts(self) -> None:
        feed = self._safe_feed()
        if feed is not None:
            feed.clear()

    def action_reset_transient(self) -> None:
        patch = {
            spec.key: False
            for spec in FLAG_SPECS
            if spec.ttl_seconds is not None
        }
        changed = self.state.apply_flags(patch)
        if changed:
            summary = ", ".join(f"{k}=NO" for k in changed)
            self._write_feed_event("ui", f"Cleared {summary}")
            self._sync_ui_and_pixels(changed)

    def action_ack_reminder(self) -> None:
        had_msg = self.state.active_reminder is not None
        changed = self.state.apply_flags({"reminder": False})
        if changed or had_msg:
            self.state.active_reminder = None
            self._write_feed_event("reminder", "Acknowledged")
            self._sync_ui_and_pixels(changed)

    def action_clear_notifications(self) -> None:
        changed = self.state.clear_notifications()
        if changed:
            summary = ", ".join(f"{k}=NO" for k in changed)
            self._write_feed_event("ui", f"Cleared unread {summary}")
            self._sync_ui_and_pixels(changed)


def main() -> None:
    """Load root-only env file when running as root and start the Textual app."""
    env_file = Path("/etc/vangogh-box/env")
    if env_file.is_file() and os.geteuid() == 0:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            os.environ.setdefault(key, val)

    app = VanGoghConsole()
    app.run()
    if app._poweroff_on_exit:
        subprocess.run(["systemctl", "poweroff"], check=False)


if __name__ == "__main__":
    main()
