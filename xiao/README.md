# `xiao/` Firmware Reference

CircuitPython firmware for the Seeed XIAO nRF52840 Sense acting as the BLE ANCS bridge over USB serial (`115200` baud) to the Raspberry Pi (`pi/serial_xiao.py`).

## Files

- `code.py` — Main CircuitPython entrypoint (copy to the XIAO `CIRCUITPY` drive).

## Behavior

- **BLE ANCS & Clean Reconnect**:
  - Advertises with `SolicitServicesAdvertisement` for `AppleNotificationCenterService` (`interval=0.2`).
  - Explicitly calls `_stop_advertising()` before starting advertising, after connecting, and on errors so `adafruit_ble` never wedges on `Already advertising`.
  - Calls `_disconnect_all()` on `ConnectionError` (including CircuitPython 10's `AUTO_RELOAD has been disconnected` error) and clears `_seen_alerts`, returning cleanly to advertising instead of holding stale `BLEConnection` handles.
  - Checks `ancs.AppleNotificationCenterService in connection` before indexing to avoid transient `KeyError` loops during pairing.
  - Emits `{"type": "status", "message": {"status": "DISCONNECTED"}}` on `ConnectionError`, and `{"type": "status", "message": {"status": "ERROR", "detail": "<exc>"}}` on other unexpected exceptions so issues surface cleanly in the Pi's `AlertFeed`.
- **Onboard LEDs (`OnboardLight`)**:
  - `D0`: Running indicator (`True` while active, `False` on error).
  - `D1` + RGB (active-low): Green when BLE connected, red when disconnected, blue on unhandled exit.
- **Real-time Phone Calls & Alert Clearing**:
  - Polls `ans.wait_for_new_notifications(timeout=0.5)` so incoming BLE notifications arrive immediately without blocking on a 30-second sleep.
  - Keeps `_seen_alerts` ultra-compact in RAM (`alert_id -> (category_id, kind)` only) so large notification backlogs on the iPhone never exhaust the nRF52840 heap; `title`, `subtitle`, and `preview` are emitted once on `"added"` and immediately discarded after `gc.collect()`.
  - Reuses the single `counts` dict and calls `gc.collect()` periodically (and inside `except MemoryError:`) to prevent heap fragmentation on CircuitPython 10.
  - Skips syncing/heartbeat overrides if `active_ans` is momentarily `None` so counts never flicker to zero during reconnect transitions.
  - When a notification disappears from `ans.active_notifications` (dismissed/read on the phone), emits a `type: "notification"` JSON line with `"event_id": "removed"` and forces an immediate `heartbeat` snapshot so the Pi clears/updates counts and removes the alert preview by `alert_id`.
  - Forces an immediate `heartbeat` snapshot whenever `ringing` (`category_id == 1`) starts/stops or any tracked count changes (zero spam for unchanged sitting alerts).
- **30-Second Heartbeat Snapshot**:
  - Every `HEARTBEAT_INTERVAL = 30.0` seconds (via `time.monotonic()`), emits the current authoritative counts:
    ```json
    {"type":"heartbeat","ble_connected":true,"ringing":false,"counts":{"unread_text":0,"missed_call":0,"voicemail":0,"apple_mail":0,"outlook_mail":0,"teams_msg":0}}
    ```
  - Matches `pi/serial_xiao.py` and `BoxState.sync_notifications()` on the Raspberry Pi.
- **Notification Events**:
  - Emits `type: "notification"` JSON lines including `event_id` (`"added"` / `"removed"`), `category_id`, `category`, `app_id`, `alert_id`, `is_preexisting`, `title`, `subtitle`, and `preview` (message body capped to 120 chars, falling back to `subtitle`, with `\r`/`\n` sanitized).
- **Exit Status**:
  - On exit, sets `onboard_light.is_error()` and prints `{"type": "status", "message": {"status": "DEAD"}}`.

## Classification Alignment

`_classify(category_id, category, app_id)` mirrors `pi/serial_xiao.py` (specific app IDs checked before generic category IDs):
- `category_id == 1` or `"incoming call"` → `ringing`
- `category_id in (2, 12)` or `"missed call"` → `missed_call`
- `category_id == 3` or `"voicemail"` in category/app ID → `voicemail`
- `com.microsoft.skype.teams` or `"teams"` in `app_id` → `teams_msg`
- `com.microsoft.Office.Outlook` or `"outlook"` in `app_id` → `outlook_mail`
- `com.apple.mobilemail`, or `category_id == 6` / `"email"` in category (no Outlook hint) → `apple_mail`
- `com.apple.MobileSMS` / `mobilesms` / `messages`, `"message"` / `"sms"` / `"text"`, or `category_id == 4` (with no non-SMS app hint) → `unread_text`
