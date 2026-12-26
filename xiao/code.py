import gc
import json
import time
import adafruit_ble
from adafruit_ble.advertising.standard import SolicitServicesAdvertisement
import adafruit_ble_apple_notification_center as ancs
import board
import digitalio

HEARTBEAT_INTERVAL = 30.0
POLL_TIMEOUT = 0.5
ADV_INTERVAL = 0.2

_SMS_APP_IDS = ("com.apple.mobilesms", "mobilesms", "messages")
_COUNT_KEYS = (
    "unread_text",
    "missed_call",
    "voicemail",
    "apple_mail",
    "outlook_mail",
    "teams_msg",
)
_KIND_TO_APP_ID = {
    "outlook_mail": "com.microsoft.Office.Outlook",
    "teams_msg": "com.microsoft.skype.teams",
    "apple_mail": "com.apple.mobilemail",
    "unread_text": "com.apple.MobileSMS",
}


class OnboardLight:

    def __init__(self):
        self.program_running_led = digitalio.DigitalInOut(board.D0)
        self.program_running_led.direction = digitalio.Direction.OUTPUT

        self.connected_led = digitalio.DigitalInOut(board.D1)
        self.connected_led.direction = digitalio.Direction.OUTPUT

        self.led_red = digitalio.DigitalInOut(board.LED_RED)
        self.led_red.direction = digitalio.Direction.OUTPUT
        self.led_red.value = True

        self.led_green = digitalio.DigitalInOut(board.LED_GREEN)
        self.led_green.direction = digitalio.Direction.OUTPUT
        self.led_green.value = True

        self.led_blue = digitalio.DigitalInOut(board.LED_BLUE)
        self.led_blue.direction = digitalio.Direction.OUTPUT
        self.led_blue.value = True

    def show_color(self, red=True, green=True, blue=True):
        self.led_red.value = red
        self.led_green.value = green
        self.led_blue.value = blue

    def is_connected(self):
        self.show_color(green=False)
        self.connected_led.value = False

    def is_disconnected(self):
        self.show_color(red=False)
        self.connected_led.value = True

    def is_running(self):
        self.program_running_led.value = True

    def is_error(self):
        self.show_color(blue=False)
        self.program_running_led.value = False

    def set_connection_status(self, is_connected=False):
        if is_connected:
            self.is_connected()
        else:
            self.is_disconnected()


onboard_light = OnboardLight()


def _clean_text(value, limit):
    if not isinstance(value, str) or not value:
        return ""
    return value[:limit].replace("\r", " ").replace("\n", " ")


def _category_name(category_id):
    if category_id is not None and 0 <= category_id < len(ancs.NOTIFICATION_CATEGORIES):
        return ancs.NOTIFICATION_CATEGORIES[category_id]
    return "Reserved"


def _classify(category_id, category, app_id):
    cat_lower = (category or "").strip().lower()
    app_lower = (app_id or "").strip().lower()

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


def _empty_counts():
    return {k: 0 for k in _COUNT_KEYS}


def _snapshot_sig(ringing, counts):
    return (
        ringing,
        counts["unread_text"],
        counts["missed_call"],
        counts["voicemail"],
        counts["apple_mail"],
        counts["outlook_mail"],
        counts["teams_msg"],
    )


class NotificationService:

    def __init__(self):
        self.radio = adafruit_ble.BLERadio()
        self._last_heartbeat = 0.0
        # Store only compact (category_id, kind) tuples in RAM; Pi holds full previews.
        self._seen_alerts = {}
        self._counts = _empty_counts()

    def _emit(self, payload):
        print(json.dumps(payload))

    def _stop_advertising(self):
        try:
            self.radio.stop_advertising()
        except Exception:
            pass

    def _disconnect_all(self):
        try:
            for conn in list(self.radio.connections):
                try:
                    conn.disconnect()
                except Exception:
                    pass
        except Exception:
            pass

    def _read_attr(self, notification, attr, limit):
        try:
            val = getattr(notification, attr)
        except Exception:
            return ""
        return _clean_text(val, limit)

    def _cache_and_emit_added(self, notification):
        alert_id = notification.id
        cat_id = notification.category_id
        cat_name = _category_name(cat_id)
        app_id = self._read_attr(notification, "app_id", 64)
        kind = _classify(cat_id, cat_name, app_id)
        self._seen_alerts[alert_id] = (cat_id, kind)

        title = self._read_attr(notification, "title", 48)
        subtitle = self._read_attr(notification, "subtitle", 48)
        body = self._read_attr(notification, "message", 96)
        preview = body or subtitle

        self._emit({
            "type": "notification",
            "event_id": "added",
            "message": {
                "category_id": cat_id,
                "category": cat_name,
                "app_id": app_id,
                "alert_id": alert_id,
                "is_preexisting": notification.preexisting,
                "title": title,
                "subtitle": subtitle,
                "preview": preview,
            },
        })

    def _emit_removed(self, alert_id, cat_id, kind):
        self._emit({
            "type": "notification",
            "event_id": "removed",
            "message": {
                "category_id": cat_id,
                "category": _category_name(cat_id),
                "app_id": _KIND_TO_APP_ID.get(kind, ""),
                "alert_id": alert_id,
                "is_preexisting": False,
                "title": "",
                "subtitle": "",
                "preview": "",
            },
        })

    def _sync_active_alerts(self, ans):
        """Sync compact _seen_alerts cache with ans.active_notifications."""
        counts = self._counts
        for k in _COUNT_KEYS:
            counts[k] = 0
        ringing = False

        active_map = ans.active_notifications

        # Detect notifications cleared/read on the phone without allocating a full set.
        removed_ids = None
        for alert_id in self._seen_alerts:
            if alert_id not in active_map:
                if removed_ids is None:
                    removed_ids = [alert_id]
                else:
                    removed_ids.append(alert_id)

        removed_any = False
        if removed_ids is not None:
            removed_any = True
            for alert_id in removed_ids:
                cat_id, kind = self._seen_alerts.pop(alert_id)
                self._emit_removed(alert_id, cat_id, kind)

        # Cache any active alert not yet seen, then compute counts from compact tuples.
        for alert_id, notification in active_map.items():
            entry = self._seen_alerts.get(alert_id)
            if entry is None:
                self._cache_and_emit_added(notification)
                entry = self._seen_alerts[alert_id]
            kind = entry[1]
            if kind == "ringing":
                ringing = True
            elif kind in counts:
                counts[kind] += 1

        return removed_any, ringing, counts

    def heartbeat(self, ringing=False, counts=None, force=False):
        now = time.monotonic()
        if not force and (now - self._last_heartbeat) < HEARTBEAT_INTERVAL:
            return
        self._last_heartbeat = now

        connected = self.radio.connected
        onboard_light.set_connection_status(connected)
        self._emit({
            "type": "heartbeat",
            "ble_connected": connected,
            "ringing": ringing if connected else False,
            "counts": counts if (connected and counts is not None) else _empty_counts(),
        })

    def get_connection(self):
        if self.radio.connected:
            self._stop_advertising()
            return
        self._seen_alerts.clear()
        gc.collect()
        self._stop_advertising()
        advertisement = SolicitServicesAdvertisement()
        advertisement.solicited_services.append(ancs.AppleNotificationCenterService)
        self.radio.start_advertising(advertisement, interval=ADV_INTERVAL)
        self.heartbeat(False, _empty_counts(), force=True)
        while not self.radio.connected:
            self.heartbeat(False, _empty_counts())
            time.sleep(1)
        self._stop_advertising()
        gc.collect()

    def run_alerts(self):
        self._seen_alerts.clear()
        gc.collect()
        prev_sig = None
        while self.radio.connected:
            active_ans = None
            for connection in self.radio.connections:
                if not connection.paired:
                    connection.pair()
                if ancs.AppleNotificationCenterService not in connection:
                    continue
                ans = connection[ancs.AppleNotificationCenterService]
                active_ans = ans

                # Returns immediately when a new BLE notification arrives.
                for notification in ans.wait_for_new_notifications(timeout=POLL_TIMEOUT):
                    self._cache_and_emit_added(notification)
                    gc.collect()

            if active_ans is None:
                time.sleep(0.1)
                continue

            removed_any, ringing, counts = self._sync_active_alerts(active_ans)
            sig = _snapshot_sig(ringing, counts)
            changed = (prev_sig is not None and sig != prev_sig) or removed_any
            self.heartbeat(ringing, counts, force=(prev_sig is None or changed))
            prev_sig = sig
            gc.collect()
            time.sleep(0.1)

    def run(self):
        onboard_light.is_running()
        while True:
            try:
                self.get_connection()
                self.run_alerts()
            except MemoryError:
                self._seen_alerts.clear()
                gc.collect()
                onboard_light.is_disconnected()
                self._emit({
                    "type": "status",
                    "message": {"status": "ERROR", "detail": "MemoryError: cleared cache"},
                })
                time.sleep(0.5)
                continue
            except ConnectionError:
                # Normal BLE drop or invalidated handle (e.g., CircuitPython AUTO_RELOAD).
                self._seen_alerts.clear()
                self._disconnect_all()
                self._stop_advertising()
                gc.collect()
                onboard_light.is_disconnected()
                self._emit({
                    "type": "status",
                    "message": {"status": "DISCONNECTED"},
                })
                time.sleep(0.5)
                continue
            except Exception as exc:
                self._seen_alerts.clear()
                self._disconnect_all()
                self._stop_advertising()
                gc.collect()
                onboard_light.is_disconnected()
                detail = _clean_text("{}: {}".format(type(exc).__name__, exc), 96)
                self._emit({
                    "type": "status",
                    "message": {"status": "ERROR", "detail": detail},
                })
                time.sleep(1)
                continue


try:
    NotificationService().run()
finally:
    onboard_light.is_error()
    print(json.dumps({"type": "status", "message": {"status": "DEAD"}}))
