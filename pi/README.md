# `pi/` Module Reference

All runtime modules run with `PYTHONPATH=/home/pi/vangogh-box/pi` and share a single `BoxState` instance created in `app.py`.

## Module Contracts

### `state.py`
- `yn(value: bool) -> str`: Formats booleans as `"YES"` / `"NO"`.
- `FlagSpec(key, label, default=False, ttl_seconds=None)`: Immutable metadata record for each tracked flag.
- `FLAG_SPECS`, `FLAG_KEYS`, `FLAG_LABELS`, `FLAG_TTLS`: Central registry used by `BoxState`, `StateWatchdog`, `FlagRack`, and `VanGoghConsole`.
- `NOTIFICATION_KEYS`: `("unread_text", "missed_call", "voicemail", "apple_mail", "outlook_mail", "teams_msg", "google_chat")`.
- `BoxState`:
  - `flags: dict[str, bool]` — Canonical state map.
  - `notification_counts: dict[str, int]` — Arrival/current counts for all keys in `NOTIFICATION_KEYS`.
  - `active_alerts: dict[str, dict[str, str]]` — Active ANCS alert preview records keyed by `alert_id` (`id`, `kind`, `label`, `name`, `preview`, `ts`).
  - `serial_alive: bool` — Property synced to `flags["serial_alive"]`.
  - `last_api_source: str | None` — Most recent sanitized `X-VanGogh-Source` header.
  - `last_heartbeat_mono: float | None`, `last_heartbeat_ts: str | None` — Last XIAO heartbeat timestamps.
  - `mark_heartbeat(mono_ts, wall_ts=None)` — Sets `serial_alive=True` and updates timestamps.
  - `upsert_alert(alert_id, kind, name, preview, wall_ts="") -> bool` — Stores or updates an active ANCS alert preview record.
  - `remove_alert(alert_id) -> bool` — Removes an active alert preview record by `alert_id`.
  - `record_notification(key) -> dict[str, bool]` — Increments `notification_counts[key]` and sets `flags[key] = True`.
  - `decrement_notification(key) -> dict[str, bool]` — Decrements `notification_counts[key]` and clears `flags[key]` at `0`.
  - `sync_notifications(counts) -> dict[str, bool]` — Reconciles `notification_counts` and flags (`count > 0`) against an authoritative snapshot from a XIAO heartbeat.
  - `clear_notifications(keys=None) -> dict[str, bool]` — Resets counts to `0`, flags to `False`, and removes matching entries from `active_alerts` (defaults to all `NOTIFICATION_KEYS`).
  - `apply_flags(patch) -> dict[str, bool]` — Applies boolean updates for known `FLAG_KEYS` and returns changed keys.
  - `to_dict() -> dict[str, object]` — Snapshot returned by the HTTP API (includes `notification_counts` and `active_alerts`).

### `config_env.py`
- `load_env_file(path: Path) -> None`: Loads `KEY=VALUE` entries from `/etc/vangogh-box/env` into `os.environ` (using `setdefault`) when running as root (`os.geteuid() == 0`).
- `env_int(name, default) -> int`, `env_float(name, default) -> float`, `env_bool(name, default=False) -> bool`: Typed environment readers shared by `app.py`, `daemon.py`, and `pushover.py`.

### `pixels.py`
- `select_mode(flags: dict[str, bool]) -> str`: Pure helper returning the highest-priority indicator mode for a `BoxState.flags` map (shared by `PixelController` and `StateApiServer`).
- `PixelConfig(pin=18, count=8, brightness=64, freq_hz=800_000, dma=10, invert=False, channel=0, rgbw=True, frame_interval=0.05, dry_run=False)`
  - When `rgbw=True` (default, matching the Adafruit **#2868** 8×5050 RGBW Natural White ~4500K stick), initializes `rpi_ws281x.PixelStrip` with `strip_type=ws.SK6812_STRIP_GRBW` and drives 4-channel `(r, g, b, w)` pixels (keeping `w=0` on saturated alerts and blending the dedicated white diode on `REMINDER`). Set `VANGOGH_PIXEL_RGBW=false` for plain 3-channel RGB strips.
- `PixelController(state, config=None, on_log=None)`:
  - `start() -> asyncio.Task[None]` — Initializes `rpi_ws281x` (or falls back to dry-run) and starts the render loop.
  - `async stop()` — Cancels the task and clears the strip.
  - `notify_flags_changed(changed=None)` — Wakes the animation loop immediately.
  - `current_mode: str` — Active indicator mode derived from `BoxState.flags`.
  - `backend: str` — Active backend status string (`rpi_ws281x(...)` or `dry-run(...)`).

Mode priority (highest to lowest):

| Priority | Condition | Mode | Animation | Banner CSS Class |
| --- | --- | --- | --- | --- |
| 1 | `ringing` | `ALERT:RINGING` | Fast amber/red strobe | `mode-ringing` |
| 2 | `coffee` | `ALERT:COFFEE` | Pulsing orange | `mode-coffee` |
| 3 | `in_meeting` | `IN:MEETING` | Steady soft violet | `mode-meeting` |
| 4 | `reminder` | `REMINDER` | Soft sky-white breath | `mode-reminder` |
| 5 | `cochlear` | `COCHLEAR:ON` | Subtle cyan-teal dot on pixel 0 | `mode-cochlear` |
| 6 | `ble_connected` and `serial_alive` | `CONNECTED` | Calm green breath | `mode-connected` |
| 7 | `serial_alive` | `SERIAL:ONLY` | Dim amber heartbeat | `mode-serial` |
| 8 | *(none)* | `STANDBY` | All pixels off | `mode-standby` |

### `gpio_hall.py`
- `HallConfig(pin=27, pull_up=True, active_state=None, bounce_time=0.05, dry_run=False)`
- `HallSensorBridge(app, state, config=None, on_flags_changed=None, on_log=None)`:
  - `start() -> str` — Attaches `gpiozero.DigitalInputDevice` callbacks (or dry-run) and syncs initial pin state into `coffee` (custom magnetic coffee coaster). Returns a status string.
  - `stop()` — Detaches callbacks and closes the device.
  - Dispatches state updates to the Textual thread via `app.call_from_thread(...)` when available.

### `gpio_meeting.py`
- `MeetingButtonConfig(pin=4, pull_up=True, bounce_time=0.05, dry_run=False)`
- `MeetingButtonBridge(app, state, config=None, on_flags_changed=None, on_log=None)`:
  - `start() -> str` — Attaches `gpiozero.Button` (or dry-run) on GPIO 4 (wired GPIO 4 ↔ GND). On each press, toggles `state.flags["in_meeting"]` on the Textual thread via `app.call_from_thread(...)`.
  - `stop()` — Detaches callbacks and closes the device.

### `gpio_controls.py`
- `ControlsConfig(running_led_pin=17, shutdown_pin=22, shutdown_hold_sec=2.0, bounce_time=0.05, dry_run=False)`
- `ControlsBridge(app, config=None, on_shutdown_requested=None, on_log=None)`:
  - `start() -> str` — Turns GPIO 17 HIGH (`gpiozero.LED`) while `VanGoghConsole` is running, and attaches a `gpiozero.Button` on GPIO 22 (wired GPIO 22 ↔ GND, `hold_time=2.0s`).
  - When GPIO 22 is held for `shutdown_hold_sec`, logs the event and invokes `on_shutdown_requested` on the Textual thread so the app shuts down cleanly and runs `systemctl poweroff`.
  - `stop()` — Turns GPIO 17 LOW and closes both devices cleanly.

### `gpio_relays.py`
- `RelayConfig(roger_pin=5, aux_pin=6, active_high=False, dry_run=False)`
- `RelayBridge(state, config=None, on_log=None)`:
  - `start() -> str` — Initializes two `gpiozero.OutputDevice` channels (`active_high=False` by default so boot pull-ups on GPIOs 5 and 6 keep both relays safely OFF) and syncs initial state.
  - `sync_state()` — Drives Relay 1 (`roger_pin`) from `state.flags["roger"]` and Relay 2 (`aux_pin`) from `state.flags["aux_relay"]`.
  - `stop()` — De-energizes both relays and closes the devices cleanly.

### `gpio_keypad.py`
- `KeypadConfig(lock_pin=13, pulse_sec=0.15, active_high=True, dry_run=False)`
- `KeypadBridge(config=None, on_log=None)`:
  - `start() -> str` — Initializes `gpiozero.OutputDevice` on `lock_pin` (GPIO 13, default pull-down at boot) set safely OFF (`active_high=True` to drive the PC817 optocoupler LED).
  - `async pulse_lock() -> bool` — Fires a non-blocking momentary pulse (`pulse_sec`, default `0.15s`) to trigger the keypad's lock command, guarding against overlapping pulses.
  - `stop()` — Forces `lock_pin` LOW and closes the device.

### `gpio_keypad_in.py`
- `KeypadInputConfig(dismiss_pin=16, meeting_off_pin=20, alive_pin=19, roger_pin=None, pull_up=True, bounce_time=0.05, alive_cooldown_sec=1.0, dry_run=False)`
- `KeypadInputBridge(app, state, config=None, on_flags_changed=None, on_dismiss=None, on_alive=None, on_log=None)`:
  - `start() -> str` — Attaches `gpiozero.Button` listeners (`pull_up=True`) on the 3 active reversed PC817/PC847 optocoupler channels (plus optional `roger_pin` when set), or falls back cleanly to dry-run.
  - `dismiss_pin` (`16`) — Calls `on_dismiss` (clears active `reminder` and unread notification alerts on the main thread).
  - `meeting_off_pin` (`20`) — Sets `in_meeting=False` if currently active.
  - `alive_pin` (`19`) — Updates `last_alive_mono` and invokes `on_alive` (rate-limited by `alive_cooldown_sec`).
  - `roger_pin` (`None` by default) — Optional `state.flags["roger"]` toggle when `VANGOGH_KP_ROGER_PIN` is configured.
  - `stop()` — Detaches callbacks and closes all initialized button devices.

### `ancs_common.py`
- `classify_notification(category_id, category, app_id) -> str | None`: Shared ANCS-to-`FLAG_SPECS` classifier (specific app IDs checked before generic category IDs).
- `is_removal_event(payload, msg) -> bool`: Detects explicit notification removal events (`event_id` in `(2, "removed")` or `action == "removed"`).
- `apply_ancs_notification(state, *, category_id, category, app_id, title="", subtitle="", preview="", alert_id=None, removed=False, wall_ts="") -> tuple[str | None, dict[str, bool]]`: Applies an ANCS event directly into `BoxState` (`record_notification`, `decrement_notification`, `upsert_alert`, `remove_alert`, or transient `ringing`) and returns `(flag_key, changed)`.

### `ancs_bluez.py`
- `BluezConfig(adapter="hci0", device_name="VanGogh-Box", target_mac=None, reconnect_delay=2.0, attr_timeout=5.0, heartbeat_interval=30.0)`
- `BluezAncsReader(state, config=None, on_flags_changed=None, on_log=None, on_heartbeat=None)`:
  - Drop-in alternative to `XiaoSerialReader` (`start() -> asyncio.Task[None]`, `async stop()`), using `dbus-fast` on the system D-Bus against BlueZ (verified working on Debian 13 trixie, BlueZ `5.82`).
  - Registers a BlueZ `Agent1` that auto-confirms pairing and rejects Classic audio profile authorizations (A2DP, AVRCP, HFP, HSP) in `AuthorizeService`, allowing `ControllerMode = dual` (visible in iOS Settings → Bluetooth) without routing call or media audio to the Pi.
  - Subscribes to ANCS Notification Source & Data Source, requests attributes (`app_id`, `title`, `subtitle`, `message`) via Control Point, collects pre-existing active notifications (`EventFlagPreExisting`, `0x04`) replayed by iOS on initial subscribe (without triggering transient `ringing` on old calls), deduplicates active `uid` counts on modify/replay, tracks active `uid -> flag_key` mappings for accurate removals, refreshes `state.mark_heartbeat(...)` every `30s` (calling `on_heartbeat` so the web dashboard's **Last Heartbeat** ticks live without spamming logs), and updates `ble_connected` and `serial_alive` (used as generic ANCS bridge health so `pixels.py`, `api_server.py`, and `web/index.html` stay unchanged).
  - Switchable at runtime via `VANGOGH_ANCS_BACKEND=bluez` (default remains `xiao`).

### `serial_xiao.py`
- `XiaoSerialReader(state, port=DEFAULT_XIAO_PORT, baudrate=115200, reconnect_delay=1.5, on_flags_changed=None, on_log=None)`:
  - Reads JSON lines from the Seeed XIAO nRF52840 Sense with automatic reconnect.
  - Target XIAO heartbeat cadence: **30 seconds** (`HEARTBEAT_INTERVAL_SEC = 30.0`).
  - Reuses `ancs_common.py` for classification, removal detection, and `BoxState` updates (re-exporting `_classify_notification` and `_is_removal_event` for compatibility).
  - `type == "status"` sets `ble_connected = (status == "CONNECTED")`.
  - `type == "heartbeat"` refreshes heartbeat timestamps and reconciles current phone state (fields may sit at top level or inside `"message"`):
    ```json
    {"type":"heartbeat","ble_connected":true,"ringing":false,"counts":{"unread_text":2,"missed_call":1,"voicemail":0,"apple_mail":1,"outlook_mail":3,"teams_msg":2}}
    ```
    Calls `state.sync_notifications(counts)` when `"counts"` is a dict, and applies optional boolean `"ble_connected"` / `"ringing"` updates.
  - `type == "notification"` classifies ANCS payloads via `classify_notification(...)` (specific app IDs checked before generic category IDs):
    - **Incoming Call** (`category_id == 1` or `"incoming call"` in `category`) → `ringing = True` (transient, 30s TTL).
    - **Missed Call** (`category_id in (2, 12)` or `"missed call"` in `category`) → `missed_call = True` (latched, count incremented).
    - **Voicemail** (`category_id == 3` or `"voicemail"` in `category` or `app_id`) → `voicemail = True` (latched, count incremented).
    - **Teams Message** (`com.microsoft.skype.teams` or `"teams"` in `app_id`) → `teams_msg = True` (latched, count incremented).
    - **Google Chat** (`com.google.Dynamite` or `"dynamite"` in `app_id`) → `google_chat = True` (latched, count incremented).
    - **Outlook Email** (`com.microsoft.Office.Outlook` or `"outlook"` in `app_id`) → `outlook_mail = True` (latched, count incremented).
    - **Apple Mail** (`com.apple.mobilemail`, or `category_id == 6` / `"email"` in `category` without an Outlook hint) → `apple_mail = True` (latched, count incremented).
    - **Unread Text** (`app_id` in `com.apple.MobileSMS` / `mobilesms` / `messages`, or `"message"`/`"sms"`/`"text"` in `category`, or `category_id == 4` with no non-SMS app hint) → `unread_text = True` (latched, count incremented).
  - If a notification payload reports removal (`event_id` in `(2, "removed")` or `action == "removed"`), it decrements that category's count and clears the flag when the count reaches `0`.
  - Updates `state.mark_heartbeat(...)` and `state.serial_alive`.

### `api_server.py`
- `StateApiServer(state, on_flags_changed=None, on_log=None, api_key=None, on_lock_action=None, get_mode=None, quiz=None)`:
  - `async start(host="0.0.0.0", port=8787)`
  - `async stop()` — Closes listening socket and any active SSE clients.
  - `broadcast_state()` — Pushes an `event: state` JSON payload (`mode`, `state`) to all connected SSE clients.
  - `broadcast_event(source, message, ts="")` — Records a feed entry in the recent ring buffer (60 items) and pushes `event: log` to all connected SSE clients.
  - Supports read-only `GET /`, `GET /events` (SSE), and `GET /state`, Quiz routes (`GET /quiz/decks`, `GET /quiz/next`, `POST /quiz/answer`, and `GET /quiz/media/<filename>` with `Accept-Ranges: bytes` / HTTP `206 Partial Content` streaming), all open behind `tailscale0` `ufw`, plus HMAC-authenticated `POST /state` and `POST /action/lock` with `X-VanGogh-Key` and sanitized `X-VanGogh-Source`.

### `web/index.html`
- Single static, zero-dependency HTML/CSS/JS display tailored for the **8.3-inch iPad mini (A17 Pro)** in Safari (`apple-mobile-web-app-capable`, `1133×744` landscape & responsive portrait). Uses a warm, high-contrast Braun-inspired desk-instrument palette (paper `#f4f1ea`, ink `#161616`) with an oversized live clock, bold mode block, 8-LED NeoPixel strip mirror, a standalone always-visible **Reminder** box (neutral when idle, highlighted sky-blue when active), grouped physical-style indicator lamps (**Connections**: `BLE`, `ANCS`, `Cochlear`; **Signals**: `Ring`, `Coffee`, `Meeting`; **Outputs**: `Roger`, `Relay 2`), a 7-category unread counter row, B-style stacked notification cards, and an **Alerts / System Log / Quiz** tab toggle. The **`Quiz`** tab supports deck selection (`NATO` Q&A, `ASL Signs`), two-way direction toggles (`A → Word` / `Word → A`; `Watch → Word` / `Word → Sign`), muted auto-looping `<video>` playback, **Reveal**, **Not Correct**, and **Correct** buttons with live due/score counts. Connects to `/events` via `EventSource` with automatic reconnect, plus a header **Refresh** button (`window.location.reload()`) for one-tap reloads inside the iPad home-screen web app.

### `reminders.py`
- `ReminderSpec(key, message, interval_seconds, active_hours=None, enabled=True)`: Immutable definition for a recurring desk reminder (`active_hours` is `(start_hour, end_hour)` in 24-hour local time, e.g. `(7, 17)` for `7:00 AM–5:00 PM`).
- `DEFAULT_REMINDERS`: `posture` (`"Check your posture"`, `1800s` / 30 min, `active_hours=(7, 17)`).
- `ReminderScheduler(reminders=None, start_mono=None)`:
  - `tick(now=None, local_dt=None) -> list[ReminderSpec]` — Returns any reminders whose interval has elapsed within `active_hours` and advances their next due time using `time.monotonic()`.
  - `reset_all(now=None)` — Reschedules all timers from `now`.

### `sound_monitor.py`
- `SoundConfig(device="plughw:CARD=B100,DEV=0", sample_rate=16000, chunk_sec=0.2, spike_db=15.0, min_dbfs=-22.0, cooldown_sec=3.0, baseline_window=25, reconnect_delay=10.0, dry_run=False)`
- `SoundMonitor(config=None, on_log=None)`:
  - Spawns `arecord -q -D <device> -f S16_LE -r <rate> -c 1 -t raw` and processes `0.2s` chunks fully locally in memory (zero internet/cloud traffic).
  - Uses a rolling **median** noise floor (so brief spikes never drag the baseline up) and emits a log-only `[sound]` line whenever loudness exceeds both `min_dbfs` and `floor + spike_db` outside `cooldown_sec`.
  - Gracefully retries if the USB mic is unplugged or unavailable, without affecting the rest of `VanGoghDaemon`.

### `pushover.py`
- `PushoverConfig(user_key=None, app_token=None, timeout_sec=10.0)`
- `PushoverClient(config=None, on_log=None)`:
  - Stdlib-only (`urllib.request` + `asyncio.to_thread`) client for Pushover's `https://api.pushover.net/1/messages.json` endpoint.
  - `enabled` property is `True` only when both `VANGOGH_PUSHOVER_USER` and `VANGOGH_PUSHOVER_TOKEN` are set.
  - `send_sync(...)` and `async send(...)` support `title`, `priority` (`-2` to `2`), `sound`, `url`, `url_title`, and emergency `retry`/`expire` parameters without ever logging credentials.
  - Directly runnable for smoke testing: `sudo python3 pi/pushover.py "Test from VanGogh Box"`.

### `store.py`
- `PERSISTED_FLAG_KEYS`: `("cochlear", "in_meeting", "roger", "aux_relay")`.
- `StoreConfig(db_path="/var/lib/vangogh-box/state.db", retention_days=30, max_rows=10_000, dry_run=False)`
- `StateStore(config=None, on_log=None)`:
  - Stdlib `sqlite3` persistence using `PRAGMA journal_mode=WAL` and `PRAGMA synchronous=NORMAL` for low SD-card wear and safe live inspection while the daemon runs.
  - `kv_state(key PRIMARY KEY, value, updated_at)` persists and restores only `PERSISTED_FLAG_KEYS` on daemon startup before initializing relays, pixels, or the web API.
  - `events(id, ts, source, kind, summary, meta_json)` logs meaningful transitions (skipping noisy raw `[BLUEZ NS ...]` trace lines) and auto-prunes to at most **`retention_days` (30 days)** and **`max_rows` (10,000 rows)**.
  - `quiz_stats(deck, item_id, seen, correct, wrong, streak, last_seen, due_at, PRIMARY KEY(deck, item_id))` stores Leitner-style spaced-repetition progress via `get_quiz_stats(deck)` and `record_quiz_answer(deck, item_id, is_correct, now=None)` (wrong → streak `0`, due `+60s`; right → `10m, 1d, 3d, 7d, 14d, 30d`).
  - Falls back cleanly to disabled/dry-run mode if the DB directory cannot be opened.

### `quiz.py`
- `QuizConfig(data_dir="pi/quiz_data", media_dir="/var/lib/vangogh-box/quiz_media/signs", signs_deck_id="signs", signs_deck_label="ASL Signs")`
- `QuizManager(store, config=None, on_log=None)`:
  - Loads JSON Q&A decks from `data_dir` (starting with `quiz_data/nato.json`, 26 letters `A`–`Z`).
  - Loads the `signs` video deck from `media_dir/signs.json` if present, otherwise auto-discovers `.mp4`, `.mov`, and `.webm` clips directly in `media_dir` (deriving clean display words from filenames).
  - `list_decks() -> list[dict[str, Any]]` — Returns deck metadata and aggregated `due`/`seen`/`correct`/`wrong` counts.
  - `next_card(deck_id, mode="forward", exclude_id=None) -> dict[str, Any] | None` — Picks the most overdue card (prioritizing unseen/due cards while avoiding immediate repeats when multiple items exist) and shapes prompt/answer fields for `"forward"` or `"reverse"`.
  - `answer(deck_id, item_id, correct) -> dict[str, Any] | None` — Persists the result via `store.record_quiz_answer(...)` and returns updated stats.
  - `resolve_media_path(filename) -> Path | None` — Traversal-safe lookup constrained to `media_dir` for allowed video extensions (`.mp4`, `.mov`, `.webm`).

### `watchdog.py`
- `StateWatchdog`:
  - `touch(keys, now=None)` — Refreshes monotonic timestamp for transient keys in `FLAG_TTLS`.
  - `expire_stale(state, now=None) -> dict[str, bool]` — Resets expired transient flags to `False`.

### `widgets/`
- `ReminderBox(Static)` (`reminder.py`) — Standalone reminder box mounted in the left column directly above `FlagRack`. Displays the active reminder message (e.g., `"Check your posture"`) in a highlighted sky-blue style when `state.flags["reminder"]` is `True`, or a dim idle state (`"No active reminder"`) otherwise.
- `CountBar(Horizontal)` (`counts.py`) — Large-numeral horizontal bar mounted directly below `#banner`, showing one tile per key in `NOTIFICATION_KEYS` (`TEXT`, `MISSED`, `VOICEMAIL`, `MAIL`, `OUTLOOK`, `TEAMS`). Each tile pairs a centered, **bold** Textual `Digits` counter on top with a horizontally centered source `Label` underneath; tiles dim when `0` and light up with their matching category color when `> 0`.
- `PreviewBox(DataTable)` (`previews.py`) — Mounted above `AlertFeed` on the right side of `#main`. Displays active ANCS alerts (newest first) with explicit column widths: `TYPE` (`width=10`, color-coded category label), `FROM` (`width=20`, sender/title), and `PREVIEW` (message body or subtitle snippet). Updates immediately on alert add/remove and clears matching entries on `u`.
- `FlagRack(DataTable)` (`flags.py`) — Displays `FLAG` (`width=12`), `STATE` (`width=11`), and `TTL` (`width=7`) rows for `FLAG_SPECS` using explicit column widths and stored `_state_col_key` so `YES (N)` counts never clip. Active notification flags with counts > 0 render as `YES (N)`. Color-coded with `rich.text.Text`:
  - `NO` (non-health): dim gray
  - `RINGING`: bold red
  - `COFFEE`: bold orange (`#ff8c00`)
  - `MEETING`: bold purple (`#c084fc`)
  - `COCHLEAR`: bold cyan
  - `TEXT`, `MAIL`, `OUTLOOK`: bright cyan/blue
  - `MISSED`, `VOICEMAIL`: bold yellow/amber
  - `TEAMS`: bright magenta
  - `XIAO`, `BLE`: green when `YES`, red when `NO`
- `AlertFeed(RichLog)` (`feed.py`) — Timestamped, **single-tag** color-coded event log. Automatically strips redundant leading module prefixes (`[PIXELS]`, `[HALL]`, `[SERIAL]`, `[API]`, `[XIAO]`). Timestamp is dim; `[source]` tags are colored by subsystem (`pixels` magenta, `xiao` cyan, `hall` orange, `api:*` green, `watchdog` yellow, `boot` bright blue, errors red).
- Note: the legacy duplicate `widgets/rack.py` has been removed.

### `app.py`
- `VanGoghConsole(App)`:
  - Wires `PixelController`, `HallSensorBridge`, `MeetingButtonBridge`, `ControlsBridge`, `RelayBridge`, `KeypadBridge`, `XiaoSerialReader`, `StateApiServer`, and `StateWatchdog`.
  - Updates `#banner` CSS class (`mode-ringing`, `mode-coffee`, `mode-meeting`, `mode-cochlear`, `mode-connected`, `mode-serial`, `mode-standby`) to match `pixels.current_mode` and displays non-notification flags (`RINGING`, `COFFEE`, `MEETING`, `COCHLEAR`, `XIAO`, `BLE`) so the banner stays compact alongside `CountBar`.
  - `#flags` pane width is `38` so `YES (N)` counts never clip.
  - Key bindings: `q` (Quit), `c` (Clear feed log), `r` (Reset transient flags), `u` (Clear unread notification flags and counts).
  - Handles `SIGINT`/`SIGTERM` by awaiting `_shutdown()` and calling `self.exit()`.
  - Routes off-thread logs and XIAO flag updates safely through `call_from_thread(...)`.
  - Touches watchdog timestamps on active transient flag changes from API, XIAO, and Hall callbacks.

### `daemon.py`
- `VanGoghDaemon`:
  - Headless pure-`asyncio` entrypoint (no Textual or TTY required) designed for `bin/vangogh-box.service`.
  - Reuses the exact same subsystems and env vars as `app.py` (`VANGOGH_ANCS_BACKEND`, `VANGOGH_BLE_*`, `VANGOGH_PIXEL_*`, `VANGOGH_HALL_*`, `VANGOGH_MEETING_*`, `VANGOGH_ROGER_*`, `VANGOGH_LOCK_*`, `VANGOGH_API_*`).
  - Exposes `call_from_thread(fn, *args, **kwargs)` backed by `loop.call_soon_threadsafe(...)` so `gpiozero` bridges work unmodified.
  - Logs structured lines to `stdout` (`journald`) and broadcasts every log and state change over SSE to the iPad mini dashboard.
  - Handles `SIGINT`/`SIGTERM` and GPIO 22 `2.0s` hold-to-shutdown (`systemctl poweroff`).
