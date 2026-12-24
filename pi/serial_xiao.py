"""Serial JSON-line reader for Seeed XIAO nRF52840 Sense ANCS and status events."""

import asyncio
from collections.abc import Callable
from datetime import datetime
import json
import time
from typing import Any

import serial_asyncio

from state import BoxState, NOTIFICATION_KEYS

DEFAULT_XIAO_PORT = (
    "/dev/serial/by-id/usb-Seeed_Seeed_XIAO_nRF52840_Sense_C741E43E1BE6F237-if00"
)
DEFAULT_BAUD = 115200
HEARTBEAT_INTERVAL_SEC = 30.0

OnFlagsChanged = Callable[[dict[str, bool]], None]
OnSerialLog = Callable[[str], None]

_SMS_APP_IDS = frozenset({"com.apple.mobilesms", "mobilesms", "messages"})


def _classify_notification(
    category_id: Any,
    category: str,
    app_id: str,
) -> str | None:
    """Map ANCS notification fields to a Van Gogh Box flag key."""
    cat_lower = category.strip().lower()
    app_lower = app_id.strip().lower()

    if category_id == 1 or "incoming call" in cat_lower:
        return "ringing"
    if category_id in (2, 12) or "missed call" in cat_lower:
        return "missed_call"
    if category_id == 3 or "voicemail" in cat_lower or "voicemail" in app_lower:
        return "voicemail"
    if app_lower == "com.microsoft.skype.teams" or "teams" in app_lower:
        return "teams_msg"
    if app_lower == "com.microsoft.office.outlook" or "outlook" in app_lower:
        return "outlook_mail"
    if app_lower == "com.apple.mobilemail" or (
        (category_id == 6 or "email" in cat_lower) and "outlook" not in app_lower
    ):
        return "apple_mail"
    if (
        app_lower in _SMS_APP_IDS
        or "message" in cat_lower
        or "sms" in cat_lower
        or "text" in cat_lower
        or (category_id == 4 and (not app_lower or "mobilesms" in app_lower))
    ):
        return "unread_text"
    return None


def _is_removal_event(payload: dict[str, Any], msg: dict[str, Any]) -> bool:
    """Return True when an ANCS payload explicitly signals notification removal."""
    event_id = payload.get("event_id", msg.get("event_id"))
    action = str(payload.get("action", msg.get("action", ""))).strip().lower()
    if isinstance(event_id, str) and event_id.strip().lower() == "removed":
        return True
    return event_id == 2 or action == "removed"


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
        changed: dict[str, bool] = {}

        if msg_type == "status":
            status = str(msg.get("status", "")).upper()
            patch["ble_connected"] = status == "CONNECTED"
            if status and status != "CONNECTED":
                self._log(f"[XIAO] Status -> {status}")
        elif msg_type == "heartbeat":
            ble = payload.get("ble_connected", msg.get("ble_connected"))
            if isinstance(ble, bool):
                patch["ble_connected"] = ble
            ringing = payload.get("ringing", msg.get("ringing"))
            if isinstance(ringing, bool):
                patch["ringing"] = ringing
            counts = payload.get("counts", msg.get("counts"))
            if isinstance(counts, dict):
                changed.update(self.state.sync_notifications(counts))
        elif msg_type == "notification":
            category_id = payload.get("category_id", msg.get("category_id"))
            category = str(payload.get("category", msg.get("category", "")))
            app_id = str(payload.get("app_id", msg.get("app_id", "")))
            title = str(payload.get("title", msg.get("title", "")))
            subtitle = str(payload.get("subtitle", msg.get("subtitle", "")))
            preview = str(
                payload.get(
                    "preview",
                    msg.get("preview", msg.get("body", msg.get("message", subtitle))),
                )
            )
            alert_id = payload.get("alert_id", msg.get("alert_id"))

            flag_key = _classify_notification(category_id, category, app_id)
            removed = _is_removal_event(payload, msg)
            alert_key = str(alert_id) if alert_id is not None else f"{flag_key}:{title}:{wall_ts}"

            if flag_key in NOTIFICATION_KEYS:
                if removed:
                    changed.update(self.state.decrement_notification(flag_key))
                    if alert_id is not None and self.state.remove_alert(alert_key):
                        changed.setdefault(flag_key, bool(self.state.flags.get(flag_key, False)))
                else:
                    changed.update(self.state.record_notification(flag_key))
                    if self.state.upsert_alert(alert_key, flag_key, title, preview, wall_ts):
                        changed.setdefault(flag_key, True)
            elif flag_key == "ringing":
                if removed:
                    if alert_id is not None and self.state.remove_alert(alert_key):
                        changed.setdefault("ringing", bool(self.state.flags.get("ringing", False)))
                else:
                    patch["ringing"] = True
                    if self.state.upsert_alert(alert_key, flag_key, title, preview, wall_ts):
                        changed.setdefault("ringing", True)

            label = app_id or category or "ANCS"
            action_tag = "REMOVED " if removed else ""
            self._log(f"[ANCS {action_tag}{label}] {title}".strip())

        changed.update(self.state.apply_flags(patch))
        if not was_alive:
            changed["serial_alive"] = True

        if changed:
            self._notify_flags(changed)
