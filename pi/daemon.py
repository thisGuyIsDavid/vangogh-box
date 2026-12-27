"""Headless asyncio daemon entrypoint for VanGogh Box (no Textual required)."""

import asyncio
from datetime import datetime
import os
from pathlib import Path
import signal
import subprocess
import threading
from typing import Any

from ancs_bluez import BluezAncsReader, BluezConfig
from api_server import StateApiServer
from gpio_controls import ControlsBridge, ControlsConfig
from gpio_hall import HallConfig, HallSensorBridge
from gpio_keypad import KeypadBridge, KeypadConfig
from gpio_meeting import MeetingButtonBridge, MeetingButtonConfig
from gpio_relays import RelayBridge, RelayConfig
from pixels import PixelConfig, PixelController
from pushover import PushoverClient
from quiz import QuizConfig, QuizManager
from reminders import ReminderScheduler
from serial_xiao import XiaoSerialReader
from sound_monitor import SoundConfig, SoundMonitor
from state import BoxState, FLAG_SPECS, yn
from store import StateStore, StoreConfig
from watchdog import StateWatchdog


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


class VanGoghDaemon:
    """Headless coordinator running API, SSE web dashboard, ANCS, GPIO, pixels, and watchdog."""

    def __init__(self) -> None:
        self.state = BoxState()
        self.watchdog = StateWatchdog()
        self.reminders = ReminderScheduler()
        self.store = StateStore(
            config=StoreConfig(
                db_path=os.environ.get("VANGOGH_DB_PATH", "/var/lib/vangogh-box/state.db").strip()
                or "/var/lib/vangogh-box/state.db",
                retention_days=_env_int("VANGOGH_DB_RETENTION_DAYS", 30),
                max_rows=_env_int("VANGOGH_DB_MAX_ROWS", 10_000),
                dry_run=_env_bool("VANGOGH_DISABLE_DB", False),
            ),
            on_log=lambda msg: self._append_log("store", msg),
        )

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
        self.sound = SoundMonitor(
            config=SoundConfig(
                device=os.environ.get("VANGOGH_SOUND_DEVICE", "plughw:CARD=B100,DEV=0").strip()
                or "plughw:CARD=B100,DEV=0",
                spike_db=_env_float("VANGOGH_SOUND_SPIKE_DB", 15.0),
                min_dbfs=_env_float("VANGOGH_SOUND_MIN_DBFS", -22.0),
                cooldown_sec=_env_float("VANGOGH_SOUND_COOLDOWN_SEC", 3.0),
                dry_run=_env_bool("VANGOGH_DISABLE_SOUND", False),
            ),
            on_log=lambda msg: self._append_log("sound", msg),
        )
        self.pushover = PushoverClient(on_log=lambda msg: self._append_log("pushover", msg))
        self.quiz = QuizManager(
            store=self.store,
            config=QuizConfig(
                data_dir=os.environ.get(
                    "VANGOGH_QUIZ_DATA_DIR",
                    str(Path(__file__).resolve().parent / "quiz_data"),
                ).strip()
                or str(Path(__file__).resolve().parent / "quiz_data"),
                media_dir=os.environ.get(
                    "VANGOGH_QUIZ_MEDIA_DIR",
                    "/var/lib/vangogh-box/quiz_media/signs",
                ).strip()
                or "/var/lib/vangogh-box/quiz_media/signs",
            ),
            on_log=lambda msg: self._append_log("quiz", msg),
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
            quiz=self.quiz,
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

        self._loop: asyncio.AbstractEventLoop | None = None
        self._main_thread_id: int | None = None
        self._stop_event: asyncio.Event | None = None
        self._shutting_down = False
        self._poweroff_on_exit = False

    def call_from_thread(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        """Minimal shim matching Textual App.call_from_thread for gpiozero bridges."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        if threading.get_ident() == self._main_thread_id:
            fn(*args, **kwargs)
        else:
            loop.call_soon_threadsafe(lambda: fn(*args, **kwargs))

    def _emit_event(self, source: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"{ts} [{source}] {message}", flush=True)
        self.api.broadcast_event(source, message, ts=ts)
        # Skip noisy raw BlueZ NS trace lines and internal store errors in SQLite history.
        if source != "store" and not message.startswith("[BLUEZ NS "):
            self.store.record_event(source=source, kind="log", summary=message)

    def _append_log(self, source: str, message: str) -> None:
        if self._main_thread_id is not None and threading.get_ident() != self._main_thread_id:
            self.call_from_thread(self._emit_event, source, message)
        else:
            self._emit_event(source, message)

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
        self._sync_hardware_and_web(changed)

    def _on_ancs_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        if self._main_thread_id is not None and threading.get_ident() != self._main_thread_id:
            self.call_from_thread(self._handle_local_change, self.ancs_backend, changed)
        else:
            self._handle_local_change(self.ancs_backend, changed)

    def _on_hall_flags_changed(self, changed: dict[str, bool]) -> None:
        active_keys = [k for k, v in changed.items() if v]
        if active_keys:
            self.watchdog.touch(active_keys)
        self._sync_hardware_and_web(changed)

    def _on_meeting_flags_changed(self, changed: dict[str, bool]) -> None:
        self._sync_hardware_and_web(changed)

    def _handle_local_change(self, source: str, changed: dict[str, bool]) -> None:
        summary = ", ".join(f"{k}={yn(v)}" for k, v in changed.items())
        self._emit_event(source, f"State -> {summary}")
        self._sync_hardware_and_web(changed)

    def _sync_hardware_and_web(self, changed: dict[str, bool] | None = None) -> None:
        if self._shutting_down:
            return
        if changed:
            self.store.save_flags(changed)
        self.relays.sync_state()
        self.pixels.notify_flags_changed(changed)
        self.api.broadcast_state()

    def _on_watchdog_tick(self) -> None:
        if self._shutting_down:
            return
        sync_needed = False
        changed_map: dict[str, bool] = {}

        expired = self.watchdog.expire_stale(self.state)
        if expired:
            summary = ", ".join(f"{k}=NO(ttl)" for k in expired)
            self._emit_event("watchdog", f"Expired {summary}")
            changed_map.update(expired)
            sync_needed = True

        due_reminders = self.reminders.tick()
        if due_reminders:
            latest = due_reminders[-1]
            self.state.active_reminder = latest.message
            rem_changed = self.state.apply_flags({"reminder": True})
            self.watchdog.touch(["reminder"])
            for spec in due_reminders:
                self._emit_event("reminder", spec.message)
            changed_map.update(rem_changed)
            sync_needed = True

        if sync_needed:
            self._sync_hardware_and_web(changed_map)

    def _request_signal_shutdown(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    def _request_poweroff_shutdown(self) -> None:
        self._poweroff_on_exit = True
        self._request_signal_shutdown()

    async def _watchdog_loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
                break
            except asyncio.TimeoutError:
                self._on_watchdog_tick()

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
        await self.sound.stop()
        await self.pixels.stop()
        self.store.close()

    async def run(self) -> int:
        self._loop = asyncio.get_running_loop()
        self._main_thread_id = threading.get_ident()
        self._stop_event = asyncio.Event()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                self._loop.add_signal_handler(sig, self._request_signal_shutdown)
            except NotImplementedError:
                pass

        store_status = self.store.open()
        restored = self.store.load_flags(self.state)
        quiz_status = self.quiz.reload()

        self.pixels.start()
        self.ancs.start()
        hall_status = self.hall.start()
        meeting_status = self.meeting_btn.start()
        controls_status = self.controls.start()
        relays_status = self.relays.start()
        keypad_status = self.keypad.start()
        sound_status = self.sound.start()

        try:
            await self.api.start(host=self.api_host, port=self.api_port)
        except Exception as exc:
            self._emit_event("api-err", f"Bind failed {self.api_host}:{self.api_port}: {exc}")
            await self._shutdown()
            return 1

        flags_tracked = ", ".join(spec.key for spec in FLAG_SPECS)
        auth_mode = "key-required" if self.api_key else "OPEN"
        self._emit_event(
            "boot",
            f"Headless daemon | ANCS: {self.ancs_backend} | Pixels: {self.pixels.backend} | "
            f"Hall: {hall_status} | Meeting: {meeting_status} | Controls: {controls_status} | "
            f"Relays: {relays_status} | Keypad: {keypad_status} | Sound: {sound_status} | "
            f"Pushover: {self.pushover.status} | Store: {store_status} | Quiz: {quiz_status}",
        )
        if restored:
            summary = ", ".join(f"{k}={yn(v)}" for k, v in restored.items())
            self._emit_event("store", f"Restored -> {summary}")
        self._emit_event(
            "api",
            f"Listening on {self.api_host}:{self.api_port} ({auth_mode}) | flags=[{flags_tracked}]",
        )
        self._sync_hardware_and_web()

        watchdog_task = asyncio.create_task(self._watchdog_loop(), name="daemon-watchdog")
        await self._stop_event.wait()
        watchdog_task.cancel()
        try:
            await watchdog_task
        except asyncio.CancelledError:
            pass
        await self._shutdown()
        return 0


def _load_env_file(path: Path) -> None:
    if not path.is_file() or os.geteuid() != 0:
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        os.environ.setdefault(key, val)


def main() -> None:
    _load_env_file(Path("/etc/vangogh-box/env"))
    daemon = VanGoghDaemon()
    rc = asyncio.run(daemon.run())
    if daemon._poweroff_on_exit:
        subprocess.run(["systemctl", "poweroff"], check=False)
    raise SystemExit(rc)


if __name__ == "__main__":
    main()
