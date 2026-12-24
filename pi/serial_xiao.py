import asyncio
from collections.abc import Callable
from datetime import datetime
import json
import time
from typing import Any

import serial_asyncio

from state import BoxState

DEFAULT_XIAO_PORT = (
    "/dev/serial/by-id/usb-Seeed_Seeed_XIAO_nRF52840_Sense_C741E43E1BE6F237-if00"
)
DEFAULT_BAUD = 115200

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnSerialLog = Callable[[str], None]


class XiaoSerialReader:
    def __init__(
        self,
        state: BoxState,
        port: str = DEFAULT_XIAO_PORT,
        baudrate: int = DEFAULT_BAUD,
        reconnect_delay: float = 1.5,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnSerialLog | None = None,
    ) -> None:
        self.state = state
        self.port = port
        self.baudrate = baudrate
        self.reconnect_delay = reconnect_delay
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="xiao-serial-reader")
        return self._task

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            self.on_log(message)

    def _notify_flags(self, changed: dict[str, bool]) -> None:
        if changed and self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            writer: asyncio.StreamWriter | None = None
            try:
                reader, writer = await serial_asyncio.open_serial_connection(
                    url=self.port,
                    baudrate=self.baudrate,
                )
                self.state.mark_heartbeat(time.monotonic())
                self._log(f"[SERIAL] Connected to {self.port}")
                self._notify_flags({"serial_alive": True})

                while not self._stop_event.is_set():
                    raw = await reader.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    self._handle_line(line)

                self._log("[SERIAL] Stream ended; reconnecting")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log(f"[SERIAL] {exc} (retry in {self.reconnect_delay:.1f}s)")
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass

                was_alive = self.state.serial_alive
                self.state.serial_alive = False
                if was_alive and not self._stop_event.is_set():
                    self._notify_flags({"serial_alive": False})

            if self._stop_event.is_set():
                break

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.reconnect_delay)
            except asyncio.TimeoutError:
                continue

    def _handle_line(self, line: str) -> None:
        now = time.monotonic()
        wall_ts = datetime.now().strftime("%H:%M:%S")

        try:
            payload: dict[str, Any] = json.loads(line)
        except json.JSONDecodeError:
            self._log(f"[SERIAL RAW] {line}")
            return

        if not isinstance(payload, dict):
            self._log(f"[SERIAL RAW] {line}")
            return

        was_alive = self.state.serial_alive
        self.state.mark_heartbeat(now, wall_ts)

        msg_type = payload.get("type")
        message = payload.get("message")
        msg = message if isinstance(message, dict) else {}

        patch: dict[str, bool] = {}

        if msg_type == "status":
            status = str(msg.get("status", "")).upper()
            patch["ble_connected"] = status == "CONNECTED"
            if status and status != "CONNECTED":
                self._log(f"[XIAO] Status -> {status}")
        elif msg_type == "notification":
            category_id = payload.get("category_id", msg.get("category_id"))
            category = str(payload.get("category", msg.get("category", "")))
            app_id = str(payload.get("app_id", msg.get("app_id", "")))
            title = str(payload.get("title", msg.get("title", "")))

            is_call = category_id in (1, 12) or category in (
                "Incoming Call",
                "Missed Call",
            )
            if is_call:
                patch["ringing"] = True

            label = app_id or category or "ANCS"
            self._log(f"[ANCS {label}] {title}".strip())

        changed = self.state.apply_flags(patch)
        if not was_alive:
            changed["serial_alive"] = True

        if changed:
            self._notify_flags(changed)
