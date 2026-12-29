"""Native Raspberry Pi BlueZ/D-Bus ANCS consumer backend (dbus-fast)."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import struct
import time
from typing import Any

from ancs_common import (
    ANCS_CATEGORY_NAMES,
    apply_ancs_notification,
    classify_notification,
)
from state import BoxState

try:
    from dbus_fast import BusType, Message, PropertyAccess, Variant
    from dbus_fast.aio import MessageBus
    from dbus_fast.errors import DBusError
    from dbus_fast.service import ServiceInterface, dbus_property, method

    _HAS_DBUS_FAST = True
except ImportError:  # pragma: no cover - dry-run / non-Linux fallback
    _HAS_DBUS_FAST = False
    BusType = None  # type: ignore[assignment]
    Message = None  # type: ignore[assignment]
    Variant = None  # type: ignore[assignment]
    MessageBus = None  # type: ignore[assignment]
    DBusError = RuntimeError  # type: ignore[assignment,misc]
    ServiceInterface = object  # type: ignore[assignment,misc]

    class PropertyAccess:  # type: ignore[no-redef]
        READ = "read"

    def dbus_property(*_args: Any, **_kwargs: Any) -> Callable[[Any], Any]:  # type: ignore[misc]
        def _wrap(fn: Any) -> Any:
            return fn

        return _wrap

    def method(*_args: Any, **_kwargs: Any) -> Callable[[Any], Any]:  # type: ignore[misc]
        def _wrap(fn: Any) -> Any:
            return fn

        return _wrap


OnFlagsChanged = Callable[[dict[str, bool]], None]
OnBluezLog = Callable[[str], None]

BLUEZ_SERVICE = "org.bluez"
OBJECT_MANAGER_IFACE = "org.freedesktop.DBus.ObjectManager"
PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
ADAPTER_IFACE = "org.bluez.Adapter1"
DEVICE_IFACE = "org.bluez.Device1"
GATT_CHAR_IFACE = "org.bluez.GattCharacteristic1"
LE_ADV_MGR_IFACE = "org.bluez.LEAdvertisingManager1"
LE_ADV_IFACE = "org.bluez.LEAdvertisement1"
AGENT_MGR_IFACE = "org.bluez.AgentManager1"
AGENT_IFACE = "org.bluez.Agent1"

ANCS_SERVICE_UUID = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"
ANCS_NOTIFICATION_SOURCE_UUID = "9fbf120d-6301-42d9-8c58-25e699a21dbd"
ANCS_CONTROL_POINT_UUID = "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9"
ANCS_DATA_SOURCE_UUID = "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb"

# Classic Bluetooth audio profile UUID prefixes rejected so iOS never routes audio to the Pi.
_REJECTED_AUDIO_UUIDS = frozenset({
    "00001108",  # Headset (HSP)
    "0000110a",  # Audio Source (A2DP)
    "0000110b",  # Audio Sink (A2DP)
    "0000110c",  # A/V Remote Control Target (AVRCP)
    "0000110d",  # Advanced Audio Distribution (A2DP)
    "0000110e",  # A/V Remote Control (AVRCP)
    "0000110f",  # A/V Remote Control Controller (AVRCP)
    "00001112",  # Headset Audio Gateway (HSP)
    "0000111e",  # Handsfree (HFP)
    "0000111f",  # Handsfree Audio Gateway (HFP)
})

# ANCS event and attribute IDs
_EVENT_ADDED = 0
_EVENT_MODIFIED = 1
_EVENT_REMOVED = 2
_EVENT_FLAG_PREEXISTING = 0x04

_CMD_GET_NOTIFICATION_ATTRIBUTES = 0
_ATTR_APP_ID = 0
_ATTR_TITLE = 1
_ATTR_SUBTITLE = 2
_ATTR_MESSAGE = 3

_ATTR_MAX_LEN = {
    _ATTR_TITLE: 64,
    _ATTR_SUBTITLE: 64,
    _ATTR_MESSAGE: 160,
}

_AGENT_PATH = "/com/vangoghbox/ancs/agent"
_ADV_PATH = "/com/vangoghbox/ancs/adv"


@dataclass
class BluezConfig:
    adapter: str = "hci0"
    device_name: str = "VanGogh-Box"
    target_mac: str | None = None
    reconnect_delay: float = 2.0
    attr_timeout: float = 5.0
    heartbeat_interval: float = 30.0


def _is_audio_uuid(uuid: str) -> bool:
    norm = uuid.strip().lower()
    return any(norm.startswith(prefix) for prefix in _REJECTED_AUDIO_UUIDS)


def parse_notification_source(data: bytes) -> tuple[int, int, int, int, int] | None:
    """Parse an 8-byte ANCS Notification Source payload."""
    if len(data) < 8:
        return None
    event_id, event_flags, category_id, category_count, uid = struct.unpack("<BBBBI", data[:8])
    return event_id, event_flags, category_id, category_count, uid


def build_get_attributes_cmd(uid: int) -> bytes:
    """Build an ANCS Control Point GetNotificationAttributes command."""
    return struct.pack(
        "<BIBBHBHBH",
        _CMD_GET_NOTIFICATION_ATTRIBUTES,
        uid,
        _ATTR_APP_ID,
        _ATTR_TITLE,
        _ATTR_MAX_LEN[_ATTR_TITLE],
        _ATTR_SUBTITLE,
        _ATTR_MAX_LEN[_ATTR_SUBTITLE],
        _ATTR_MESSAGE,
        _ATTR_MAX_LEN[_ATTR_MESSAGE],
    )


def parse_attribute_response(buf: bytes) -> tuple[int, dict[int, str], int] | None:
    """Parse a complete ANCS Data Source attribute response from buf.

    Returns (uid, {attr_id: decoded_text}, consumed_bytes), or None if more bytes are needed.
    """
    if len(buf) < 5:
        return None
    cmd_id, uid = struct.unpack_from("<BI", buf, 0)
    if cmd_id != _CMD_GET_NOTIFICATION_ATTRIBUTES:
        return None
    pos = 5
    attrs: dict[int, str] = {}
    expected = (_ATTR_APP_ID, _ATTR_TITLE, _ATTR_SUBTITLE, _ATTR_MESSAGE)
    for _ in expected:
        if pos + 3 > len(buf):
            return None
        attr_id, length = struct.unpack_from("<BH", buf, pos)
        pos += 3
        if pos + length > len(buf):
            return None
        attrs[attr_id] = buf[pos : pos + length].decode("utf-8", errors="replace")
        pos += length
    return uid, attrs, pos


if _HAS_DBUS_FAST:

    class _AncsAgent(ServiceInterface):
        """BlueZ Agent1 that auto-confirms pairing and rejects Classic audio profiles."""

        def __init__(self, on_log: Callable[[str], None]) -> None:
            super().__init__(AGENT_IFACE)
            self._log = on_log

        @method()
        def Release(self) -> None:  # noqa: N802
            pass

        @method()
        def RequestConfirmation(self, device: "o", passkey: "u") -> None:  # type: ignore[name-defined]  # noqa: N802,F821
            self._log(f"[BLUEZ] Auto-confirming passkey {passkey:06d} for {device.rsplit('/', 1)[-1]}")

        @method()
        def RequestAuthorization(self, device: "o") -> None:  # type: ignore[name-defined]  # noqa: N802,F821
            self._log(f"[BLUEZ] Authorizing pairing for {device.rsplit('/', 1)[-1]}")

        @method()
        def AuthorizeService(self, device: "o", uuid: "s") -> None:  # type: ignore[name-defined]  # noqa: N802,F821
            if _is_audio_uuid(uuid):
                self._log(f"[BLUEZ] Rejecting audio profile {uuid} from {device.rsplit('/', 1)[-1]}")
                raise DBusError("org.bluez.Error.Rejected", "audio profiles disabled")
            self._log(f"[BLUEZ] Allowing service {uuid} for {device.rsplit('/', 1)[-1]}")

        @method()
        def Cancel(self) -> None:  # noqa: N802
            pass

    class _AncsAdvertisement(ServiceInterface):
        """LEAdvertisement1 soliciting ANCS so iOS exposes notifications cleanly."""

        def __init__(self, local_name: str) -> None:
            super().__init__(LE_ADV_IFACE)
            self._local_name = local_name

        @dbus_property(access=PropertyAccess.READ)
        def Type(self) -> "s":  # type: ignore[name-defined]  # noqa: N802,F821
            return "peripheral"

        @dbus_property(access=PropertyAccess.READ)
        def LocalName(self) -> "s":  # type: ignore[name-defined]  # noqa: N802,F821
            return self._local_name

        @dbus_property(access=PropertyAccess.READ)
        def SolicitUUIDs(self) -> "as":  # type: ignore[name-defined]  # noqa: N802,F821
            return [ANCS_SERVICE_UUID]

        @dbus_property(access=PropertyAccess.READ)
        def Discoverable(self) -> "b":  # type: ignore[name-defined]  # noqa: N802,F821
            return True

        @method()
        def Release(self) -> None:  # noqa: N802
            pass


class BluezAncsReader:
    """Drop-in BlueZ ANCS consumer backend matching XiaoSerialReader's interface."""

    def __init__(
        self,
        state: BoxState,
        config: BluezConfig | None = None,
        on_flags_changed: OnFlagsChanged | None = None,
        on_log: OnBluezLog | None = None,
        on_heartbeat: Callable[[], None] | None = None,
    ) -> None:
        self.state = state
        self.config = config or BluezConfig()
        self.on_flags_changed = on_flags_changed
        self.on_log = on_log
        self.on_heartbeat = on_heartbeat
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._bus: Any = None
        self._active_uids: dict[int, tuple[int, str]] = {}
        self._attr_buf = bytearray()
        self._pending_meta: dict[int, tuple[int, str, bool]] = {}
        self._cp_lock = asyncio.Lock()

    def start(self) -> asyncio.Task[None]:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="bluez-ancs-reader")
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
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            self.on_log(message)

    def _notify_flags(self, changed: dict[str, bool]) -> None:
        if changed and self.on_flags_changed is not None:
            self.on_flags_changed(changed)

    def _mark_bridge_alive(self, alive: bool) -> None:
        now = time.monotonic()
        wall_ts = datetime.now().strftime("%H:%M:%S")
        was_alive = self.state.serial_alive
        if alive:
            self.state.mark_heartbeat(now, wall_ts)
            if not was_alive:
                self._notify_flags({"serial_alive": True})
        else:
            self.state.serial_alive = False
            if was_alive:
                self._notify_flags({"serial_alive": False})

    def _tick_heartbeat(self) -> None:
        now = time.monotonic()
        wall_ts = datetime.now().strftime("%H:%M:%S")
        self.state.mark_heartbeat(now, wall_ts)
        if self.on_heartbeat is not None:
            try:
                self.on_heartbeat()
            except Exception:
                pass

    async def _run_loop(self) -> None:
        if not _HAS_DBUS_FAST:
            self._log("[BLUEZ] dbus-fast not installed; run: pip install dbus-fast")
            return

        adapter_path = f"/org/bluez/{self.config.adapter}"
        target_mac_norm = self.config.target_mac.strip().upper() if self.config.target_mac else None

        while not self._stop_event.is_set():
            try:
                bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
                self._bus = bus
                self._log(f"[BLUEZ] Connected to system D-Bus ({self.config.adapter})")
                self._mark_bridge_alive(True)

                agent = _AncsAgent(self._log)
                adv = _AncsAdvertisement(self.config.device_name)
                bus.export(_AGENT_PATH, agent)
                bus.export(_ADV_PATH, adv)

                await self._call(
                    BLUEZ_SERVICE, "/org/bluez", AGENT_MGR_IFACE, "RegisterAgent", "os",
                    [_AGENT_PATH, "DisplayYesNo"],
                )
                await self._call(
                    BLUEZ_SERVICE, "/org/bluez", AGENT_MGR_IFACE, "RequestDefaultAgent", "o",
                    [_AGENT_PATH],
                )
                try:
                    await self._call(
                        BLUEZ_SERVICE, adapter_path, PROPERTIES_IFACE, "Set", "ssv",
                        [ADAPTER_IFACE, "Powered", Variant("b", True)],
                    )
                    await self._call(
                        BLUEZ_SERVICE, adapter_path, PROPERTIES_IFACE, "Set", "ssv",
                        [ADAPTER_IFACE, "Alias", Variant("s", self.config.device_name)],
                    )
                    await self._call(
                        BLUEZ_SERVICE, adapter_path, PROPERTIES_IFACE, "Set", "ssv",
                        [ADAPTER_IFACE, "Pairable", Variant("b", True)],
                    )
                    await self._call(
                        BLUEZ_SERVICE, adapter_path, PROPERTIES_IFACE, "Set", "ssv",
                        [ADAPTER_IFACE, "Discoverable", Variant("b", True)],
                    )
                except Exception as exc:
                    self._log(f"[BLUEZ] Adapter setup warning: {exc}")

                adv_registered = False
                try:
                    await self._call(
                        BLUEZ_SERVICE, adapter_path, LE_ADV_MGR_IFACE,
                        "RegisterAdvertisement", "oa{sv}", [_ADV_PATH, {}],
                    )
                    adv_registered = True
                    self._log(f"[BLUEZ] Advertising as '{self.config.device_name}' (ANCS)")
                except Exception as exc:
                    self._log(f"[BLUEZ] Advertisement warning: {exc}")

                try:
                    await self._monitor_devices(bus, adapter_path, target_mac_norm)
                finally:
                    if adv_registered:
                        try:
                            await self._call(
                                BLUEZ_SERVICE, adapter_path, LE_ADV_MGR_IFACE,
                                "UnregisterAdvertisement", "o", [_ADV_PATH],
                            )
                        except Exception:
                            pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log(f"[BLUEZ] {exc} (retry in {self.config.reconnect_delay:.1f}s)")
                self._mark_bridge_alive(False)
                self._set_ble_connected(False)
            finally:
                if self._bus is not None:
                    try:
                        self._bus.disconnect()
                    except Exception:
                        pass
                    self._bus = None

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.config.reconnect_delay)
            except asyncio.TimeoutError:
                continue

        self._set_ble_connected(False)
        self._mark_bridge_alive(False)

    def _set_ble_connected(self, connected: bool) -> None:
        changed = self.state.apply_flags({"ble_connected": connected})
        if changed:
            self._notify_flags(changed)

    async def _call(
        self,
        dest: str,
        path: str,
        iface: str,
        member: str,
        sig: str = "",
        body: list[Any] | None = None,
    ) -> Any:
        reply = await self._bus.call(
            Message(
                destination=dest,
                path=path,
                interface=iface,
                member=member,
                signature=sig,
                body=body or [],
            )
        )
        if reply.message_type.name == "ERROR":
            raise RuntimeError(f"{reply.error_name}: {reply.body}")
        return reply.body

    async def _get_managed_objects(self) -> dict[str, dict[str, dict[str, Any]]]:
        body = await self._call(BLUEZ_SERVICE, "/", OBJECT_MANAGER_IFACE, "GetManagedObjects")
        return body[0] if body else {}

    def _find_connected_device(
        self,
        objects: dict[str, dict[str, dict[str, Any]]],
        adapter_path: str,
        target_mac_norm: str | None,
    ) -> tuple[str, str] | None:
        for path, ifaces in objects.items():
            if not path.startswith(adapter_path + "/dev_"):
                continue
            dev = ifaces.get(DEVICE_IFACE)
            if not dev:
                continue
            connected = dev.get("Connected")
            if not (connected and connected.value):
                continue
            addr_var = dev.get("Address")
            addr = str(addr_var.value).upper() if addr_var else ""
            if target_mac_norm and addr != target_mac_norm:
                continue
            name_var = dev.get("Name") or dev.get("Alias")
            name = str(name_var.value) if name_var else addr
            return path, name
        return None

    def _find_ancs_chars(
        self,
        objects: dict[str, dict[str, dict[str, Any]]],
        device_path: str,
    ) -> dict[str, str]:
        found: dict[str, str] = {}
        wanted = {
            ANCS_NOTIFICATION_SOURCE_UUID: "ns",
            ANCS_CONTROL_POINT_UUID: "cp",
            ANCS_DATA_SOURCE_UUID: "ds",
        }
        prefix = device_path + "/"
        for path, ifaces in objects.items():
            if not path.startswith(prefix):
                continue
            char = ifaces.get(GATT_CHAR_IFACE)
            if not char or "UUID" not in char:
                continue
            uuid = str(char["UUID"].value).lower()
            role = wanted.get(uuid)
            if role:
                found[role] = path
        return found

    async def _monitor_devices(
        self,
        bus: Any,
        adapter_path: str,
        target_mac_norm: str | None,
    ) -> None:
        current_dev: str | None = None
        chars: dict[str, str] = {}
        ns_path: str | None = None
        ds_path: str | None = None
        cp_path: str | None = None
        last_diag: tuple[bool, tuple[str, ...]] | None = None
        self._attr_buf.clear()
        self._pending_meta.clear()

        def on_msg(msg: Any) -> bool:
            try:
                if msg.interface != PROPERTIES_IFACE or msg.member != "PropertiesChanged":
                    return False
                if len(msg.body) < 2:
                    return False
                iface_name, changed_props = msg.body[0], msg.body[1]
                if iface_name != GATT_CHAR_IFACE or "Value" not in changed_props:
                    return False
                raw = bytes(changed_props["Value"].value)
                if msg.path == ns_path:
                    asyncio.create_task(self._on_notification_source(raw, cp_path))
                elif msg.path == ds_path:
                    self._on_data_source(raw)
            except Exception as exc:
                self._log(f"[BLUEZ] Signal handler error: {exc}")
            return False

        bus.add_message_handler(on_msg)
        try:
            await self._call(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "AddMatch",
                "s",
                [f"type='signal',interface='{PROPERTIES_IFACE}',member='PropertiesChanged'"],
            )
            last_hb = time.monotonic()
            while not self._stop_event.is_set():
                now_mono = time.monotonic()
                if now_mono - last_hb >= self.config.heartbeat_interval:
                    last_hb = now_mono
                    self._tick_heartbeat()
                objects = await self._get_managed_objects()
                found = self._find_connected_device(objects, adapter_path, target_mac_norm)
                if found is None:
                    if current_dev is not None:
                        self._log("[BLUEZ] iPhone disconnected; waiting...")
                        current_dev = None
                        ns_path = ds_path = cp_path = None
                        self._set_ble_connected(False)
                    await asyncio.sleep(1.0)
                    continue

                dev_path, dev_name = found
                if dev_path != current_dev:
                    current_dev = dev_path
                    self._log(f"[BLUEZ] Connected to {dev_name}")
                    self._set_ble_connected(True)
                    chars = {}
                    ns_path = ds_path = cp_path = None
                    last_diag = None
                    try:
                        await self._call(
                            BLUEZ_SERVICE, dev_path, PROPERTIES_IFACE, "Set", "ssv",
                            [DEVICE_IFACE, "Trusted", Variant("b", True)],
                        )
                    except Exception as exc:
                        self._log(f"[BLUEZ] Trusted flag warning: {exc}")

                if not (ns_path and ds_path and cp_path):
                    dev_props = objects.get(dev_path, {}).get(DEVICE_IFACE, {})
                    resolved_var = dev_props.get("ServicesResolved")
                    resolved = bool(resolved_var.value) if resolved_var else False
                    chars = self._find_ancs_chars(objects, dev_path)
                    diag = (resolved, tuple(sorted(chars)))
                    if diag != last_diag:
                        last_diag = diag
                        self._log(
                            f"[BLUEZ] GATT status: ServicesResolved={resolved} "
                            f"chars={list(diag[1])}"
                        )
                    if {"ns", "cp", "ds"}.issubset(chars):
                        ns_path = chars["ns"]
                        cp_path = chars["cp"]
                        ds_path = chars["ds"]
                        await self._call(BLUEZ_SERVICE, ds_path, GATT_CHAR_IFACE, "StartNotify")
                        await self._call(BLUEZ_SERVICE, ns_path, GATT_CHAR_IFACE, "StartNotify")
                        self._log("[BLUEZ] ANCS subscribed and ready")
                await asyncio.sleep(2.0)
        finally:
            bus.remove_message_handler(on_msg)

    async def _on_notification_source(self, raw: bytes, cp_path: str | None) -> None:
        parsed = parse_notification_source(raw)
        if parsed is None:
            self._log(f"[BLUEZ NS] Short payload len={len(raw)}")
            return
        event_id, event_flags, category_id, _count, uid = parsed
        preexisting = bool(event_flags & _EVENT_FLAG_PREEXISTING)
        category = ANCS_CATEGORY_NAMES.get(category_id, "Other")
        wall_ts = datetime.now().strftime("%H:%M:%S")
        self.state.mark_heartbeat(time.monotonic(), wall_ts)

        if event_id == _EVENT_REMOVED:
            prev_cat_id, prev_app_id = self._active_uids.pop(uid, (category_id, ""))
            prev_cat = ANCS_CATEGORY_NAMES.get(prev_cat_id, category)
            flag_key, changed = apply_ancs_notification(
                self.state,
                category_id=prev_cat_id,
                category=prev_cat,
                app_id=prev_app_id,
                alert_id=uid,
                removed=True,
                wall_ts=wall_ts,
            )
            self._log(f"[BLUEZ REMOVED {prev_app_id or prev_cat}] uid={uid}")
            if changed:
                self._notify_flags(changed)
            return

        if event_id in (_EVENT_ADDED, _EVENT_MODIFIED) and cp_path:
            tag = "REPLAY" if preexisting else "LIVE"
            self._log(f"[BLUEZ NS {tag}] event={event_id} flags=0x{event_flags:02x} cat={category} uid={uid}")
            self._pending_meta[uid] = (category_id, wall_ts, preexisting)
            cmd = build_get_attributes_cmd(uid)
            try:
                async with self._cp_lock:
                    await self._call(
                        BLUEZ_SERVICE,
                        cp_path,
                        GATT_CHAR_IFACE,
                        "WriteValue",
                        "aya{sv}",
                        [cmd, {"type": Variant("s", "request")}],
                    )
            except Exception as exc:
                self._pending_meta.pop(uid, None)
                self._log(f"[BLUEZ] Attribute request failed for uid={uid}: {exc}")

    def _on_data_source(self, raw: bytes) -> None:
        self._attr_buf.extend(raw)
        if not raw:
            return
        while True:
            if self._attr_buf and self._attr_buf[0] != _CMD_GET_NOTIFICATION_ATTRIBUTES:
                self._log(
                    f"[BLUEZ DS] Unexpected cmd_id={self._attr_buf[0]} "
                    f"len={len(self._attr_buf)}; clearing buffer"
                )
                self._attr_buf.clear()
                return
            result = parse_attribute_response(bytes(self._attr_buf))
            if result is None:
                # Cap runaway buffer if packets are dropped.
                if len(self._attr_buf) > 4096:
                    self._log(f"[BLUEZ DS] Buffer overflow ({len(self._attr_buf)}B); clearing")
                    self._attr_buf.clear()
                return
            uid, attrs, consumed = result
            del self._attr_buf[:consumed]
            category_id, wall_ts, preexisting = self._pending_meta.pop(
                uid,
                (0, datetime.now().strftime("%H:%M:%S"), False),
            )
            app_id = attrs.get(_ATTR_APP_ID, "")
            title = attrs.get(_ATTR_TITLE, "")
            subtitle = attrs.get(_ATTR_SUBTITLE, "")
            message = attrs.get(_ATTR_MESSAGE, "")
            category = ANCS_CATEGORY_NAMES.get(category_id, "Other")
            flag_key = classify_notification(category_id, category, app_id)

            # Don't strobe ringing for old call notifications replayed on initial connect.
            if preexisting and flag_key == "ringing":
                self._log(f"[BLUEZ REPLAY SKIP ringing] {title}".strip())
                continue

            already_active = uid in self._active_uids
            self._active_uids[uid] = (category_id, app_id)
            if already_active:
                changed: dict[str, bool] = {}
                if flag_key and self.state.upsert_alert(
                    uid, flag_key, title, message or subtitle, wall_ts
                ):
                    changed[flag_key] = bool(self.state.flags.get(flag_key, False))
            else:
                _flag_key, changed = apply_ancs_notification(
                    self.state,
                    category_id=category_id,
                    category=category,
                    app_id=app_id,
                    title=title,
                    subtitle=subtitle,
                    preview=message or subtitle,
                    alert_id=uid,
                    removed=False,
                    wall_ts=wall_ts,
                )
            tag = "REPLAY " if preexisting else ""
            self._log(f"[BLUEZ {tag}{app_id or category}] {title}".strip())
            if changed:
                self._notify_flags(changed)
