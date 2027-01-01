# VanGogh Box

Raspberry Pi–based alert and device-state console that tracks real-world household and personal signals (incoming/missed phone calls, unread texts, voicemails, emails, Teams messages, coffee coaster Hall sensor, cochlear implant status, and XIAO serial/BLE health), drives a physical NeoPixel indicator strip, and renders a color-coded, headless-friendly Textual TUI (`VanGoghConsole`).

## Architecture & Repository Layout

Hardware, serial, API, state, watchdog, and UI logic stay separated into dedicated modules:

- `pi/state.py` — Single source of truth for flags (`FLAG_SPECS`, `FLAG_KEYS`, `FLAG_LABELS`, `FLAG_TTLS`), `NOTIFICATION_KEYS`, `yn()` formatting helper, and the `BoxState` dataclass (including `serial_alive` property sync, `mark_heartbeat()`, and `notification_counts`).
- `pi/config_env.py` — Shared environment-parsing and root-only `/etc/vangogh-box/env` loader (`load_env_file`, `env_int`, `env_float`, `env_bool`) reused by `app.py`, `daemon.py`, and `pushover.py`.
- `pi/app.py` — `VanGoghConsole` Textual TUI entrypoint coordinating all subsystems, dynamic mode-colored `#banner`, signal-safe shutdown, watchdog ticks, and cross-thread log/UI updates.
- `pi/daemon.py` — `VanGoghDaemon` headless `asyncio` entrypoint (no Textual/TTY required) running the exact same subsystems, GPIO bridges, ANCS backend, watchdog/reminders, and HTTP/SSE web dashboard for `systemd`.
- `pi/api_server.py` — `StateApiServer` asyncio HTTP server on port `8787` serving the live web display (`GET /`, `GET /events` SSE, `GET /state`), Quiz endpoints + HTTP `206` byte-range media streaming (`GET /quiz/decks`, `GET /quiz/next`, `POST /quiz/answer`, `GET /quiz/media/<file>`), and HMAC-authenticated control routes (`POST /state`, `POST /action/lock`) with header-only `X-VanGogh-Source` tracking.
- `pi/web/index.html` — Single self-contained, zero-dependency web dashboard for iPad/phone/browser viewing over Tailscale (mirrors `CountBar`, standalone `ReminderBox`, `FlagRack`, `PreviewBox`, `AlertFeed`, simulated NeoPixel strip, and a 3rd **`Quiz`** tab for NATO Q&A and ASL video practice).
- `pi/ancs_common.py` — Shared ANCS notification classifier (`classify_notification`), removal detector (`is_removal_event`), and `BoxState` update helper (`apply_ancs_notification`) reused by both ANCS backends.
- `pi/serial_xiao.py` — `XiaoSerialReader` reading JSON-line ANCS/status/heartbeat events from a Seeed XIAO nRF52840 Sense over USB (`serial_asyncio`, 115200 baud), classifying incoming calls, missed calls, voicemails, unread texts, Apple Mail, Outlook, and Teams messages.
- `pi/ancs_bluez.py` — `BluezAncsReader` native Raspberry Pi BlueZ/D-Bus (`dbus-fast`) ANCS consumer backend (selectable via `VANGOGH_ANCS_BACKEND=bluez`), advertising ANCS solicitation, rejecting Classic audio profile authorizations (A2DP/AVRCP/HFP/HSP), and streaming live notifications directly into `BoxState`.
- `pi/pixels.py` — `PixelController` and `PixelConfig` driving NeoPixels on GPIO 18 via `rpi_ws281x`, with automatic dry-run fallback when hardware isn't available.
- `pi/gpio_hall.py` — `HallSensorBridge` and `HallConfig` mapping a pull-up Hall-effect sensor on GPIO 27 (`gpiozero`, custom magnetic coffee coaster) into `coffee` on the UI thread.
- `pi/gpio_meeting.py` — `MeetingButtonBridge` and `MeetingButtonConfig` toggling `in_meeting` on the UI thread from a pull-up push button on GPIO 4.
- `pi/gpio_controls.py` — `ControlsBridge` and `ControlsConfig` driving the app-running LED output on GPIO 17 and a hold-to-shutdown push button on GPIO 22 (`systemctl poweroff`).
- `pi/gpio_relays.py` — `RelayBridge` and `RelayConfig` driving the 2-relay hobby board (active-low default on pull-up GPIOs 5 and 6): Relay 1 (`roger_pin=5`) mirrors `roger` for Roger base power, Relay 2 (`aux_pin=6`) mirrors `aux_relay`.
- `pi/gpio_keypad.py` — `KeypadBridge` and `KeypadConfig` sending a momentary active-high pulse on GPIO 13 (via a PC817 DIP-4 optocoupler) to trigger the keypad `lock` command.
- `pi/gpio_keypad_in.py` — `KeypadInputBridge` and `KeypadInputConfig` listening to 3 optically isolated (reversed PC817 / PC847) keypad → Pi pulse inputs (`pull_up=True`): GPIO 16 (dismiss reminder / alerts), GPIO 20 (meeting light off), and GPIO 19 (proof-of-life activity pulse for future auto-lock). Optional 4th `roger` toggle pin (`VANGOGH_KP_ROGER_PIN`) is disabled by default.
- `pi/reminders.py` — `ReminderScheduler` and `ReminderSpec` driving recurring monotonic desk reminders (default: `posture` every `30m`, active `7:00 AM–5:00 PM` local time) into the transient `reminder` flag and `active_reminder` message.
- `pi/sound_monitor.py` — `SoundMonitor` and `SoundConfig` reading local raw PCM from a USB mic via `arecord` (default `plughw:CARD=B100,DEV=0`, zero network/cloud audio) and logging adaptive room-noise spikes (log-only first pass for threshold tuning).
- `pi/pushover.py` — `PushoverClient` and `PushoverConfig` providing a lightweight stdlib-only async/sync helper for sending Pushover push notifications (mirroring to Apple Watch) via `VANGOGH_PUSHOVER_USER` and `VANGOGH_PUSHOVER_TOKEN`.
- `pi/store.py` — `StateStore` and `StoreConfig` persisting latched flags (`cochlear`, `in_meeting`, `roger`, `aux_relay`) in `kv_state`, meaningful transitions in an auto-pruned `events` SQLite WAL log (`30 days` or `10,000` rows), and Leitner-style spaced-repetition progress in `quiz_stats` (default `/var/lib/vangogh-box/state.db`).
- `pi/quiz.py` — `QuizManager` and `QuizConfig` powering two-way Q&A decks (e.g., `nato` from `pi/quiz_data/nato.json`) and sign-language video clip decks (`signs` from `signs.json` or auto-discovered `.mp4`/`.mov`/`.webm` clips under `VANGOGH_QUIZ_MEDIA_DIR`).
- `pi/quiz_data/nato.json` — Built-in 26-item NATO phonetic alphabet deck (`A`–`Z`).
- `pi/watchdog.py` — `StateWatchdog` expiring transient flags based on `FLAG_TTLS` without touching latched flags.
- `pi/widgets/` — Textual widgets: `CountBar` (`counts.py`, large bold `Digits` readout bar below `#banner`), `ReminderBox` (`reminder.py`, standalone reminder panel above `FlagRack` in the left column), color-coded `FlagRack` (`flags.py`, showing `YES (N)` counts for notification flags), `PreviewBox` (`previews.py`, showing alert type, sender name, and message preview for active ANCS alerts), and single-tag color-coded `AlertFeed` (`feed.py`), exported from `__init__.py`.
- `xiao/` — CircuitPython ANCS bridge firmware (`code.py`) for the Seeed XIAO nRF52840 Sense. See [`xiao/README.md`](xiao/README.md).
- `macropad/` — CircuitPython firmware (`code.py`, `breakouts.py`) for the Adafruit MacroPad RP2040 + PCF8574 (`#5545`) I2C expander wired across the 5× PC817 optocouplers. See [`macropad/README.md`](macropad/README.md).
- `bin/dev-tmux.sh` — Lifecycle launcher script (`start|restart|attach|stop|status|logs`) running under a root `tmux` session named `vangogh` (automatically stops `vangogh-box.service` first).
- `bin/vangogh-box.service` — Ready-to-install `systemd` unit running headless `pi/daemon.py` on boot with automatic restart.
- `bin/backup-state.sh` — WAL-safe SQLite backup script using Python's `sqlite3.Connection.backup()` with `PRAGMA integrity_check` and automatic rotation (keeps the latest `7` snapshots by default under `/var/backups/vangogh-box`).
- `enclosure/` — Cricut-ready 6" × 4" faceplate draft (`vangogh_faceplate_6x4.svg`, `6in × 4in` at `72 pt/in` with separated `cut-layer` / `guides-non-cut` / `labels-non-cut`) and blueprint preview (`vangogh_faceplate_6x4_preview.png`).

See [`pi/README.md`](pi/README.md) for module-level interfaces, callback contracts, ANCS classification rules, UI color coding, and NeoPixel mode priority.

## State Registry (`pi/state.py`)

| Key | Label | Default | TTL | Source |
| --- | --- | --- | --- | --- |
| `ringing` | `RINGING` | `False` | `30s` (transient) | XIAO ANCS incoming call events, HTTP API |
| `coffee` | `COFFEE` | `False` | `120s` (transient) | GPIO 27 Hall sensor (coffee coaster), HTTP API |
| `reminder` | `REMINDER` | `False` | `60s` (transient) | `ReminderScheduler` (`posture` every 30m, 7 AM–5 PM), HTTP API |
| `in_meeting` | `MEETING` | `False` | Latch (no TTL) | GPIO 4 push button (toggle), HTTP API (iOS/iPadOS Shortcut / Focus) |
| `cochlear` | `COCHLEAR` | `False` | Latch (no TTL) | HTTP API (proximity/presence indicator: ON = near phone, OFF = nighttime/away; independent of Relay 1) |
| `roger` | `ROGER` | `False` | Latch (no TTL) | HTTP API (drives Roger base power relay on GPIO 5) |
| `aux_relay` | `RELAY2` | `False` | Latch (no TTL) | HTTP API (drives second relay on GPIO 6) |
| `unread_text` | `TEXT` | `False` | Latch (no TTL) | XIAO ANCS SMS/iMessage events, HTTP API |
| `missed_call` | `MISSED` | `False` | Latch (no TTL) | XIAO ANCS missed call events, HTTP API |
| `voicemail` | `VOICEMAIL` | `False` | Latch (no TTL) | XIAO ANCS voicemail events, HTTP API |
| `apple_mail` | `MAIL` | `False` | Latch (no TTL) | XIAO ANCS Apple Mail events, HTTP API |
| `outlook_mail` | `OUTLOOK` | `False` | Latch (no TTL) | XIAO ANCS Outlook email events, HTTP API |
| `teams_msg` | `TEAMS` | `False` | Latch (no TTL) | XIAO/BlueZ ANCS Teams message events, HTTP API |
| `google_chat` | `GCHAT` | `False` | Latch (no TTL) | ANCS Google Chat events (`com.google.Dynamite`), HTTP API |
| `serial_alive` | `XIAO` | `False` | Latch (no TTL) | `XiaoSerialReader` |
| `ble_connected` | `BLE` | `False` | Latch (no TTL) | `XiaoSerialReader` |

`BoxState.serial_alive` is a property backed by `BoxState.flags["serial_alive"]`, so direct reads/writes in `XiaoSerialReader` stay synchronized with `FlagRack`, `PixelController`, and `GET /state`. `BoxState.mark_heartbeat(mono_ts, wall_ts=None)` updates `last_heartbeat_mono`, `last_heartbeat_ts`, and sets `serial_alive` to `True`. `BoxState.notification_counts` tracks per-category arrival/current counts for `unread_text`, `missed_call`, `voicemail`, `apple_mail`, `outlook_mail`, `teams_msg`, and `google_chat`, shown in `FlagRack` as `YES (N)` when active; 30-second XIAO `heartbeat` snapshots reconcile these counts against the phone's current alerts via `sync_notifications()`. `BoxState.active_alerts` stores active ANCS alert previews (`id`, `kind`, `label`, `name`, `preview`, `ts`) displayed in `PreviewBox` and included in `GET /state`.

## HTTP State API (`pi/api_server.py`)

- **Bind**: `VANGOGH_API_HOST` (default `0.0.0.0`), `VANGOGH_API_PORT` (default `8787`).
- **Auth**: `X-VanGogh-Key` header verified with `hmac.compare_digest` against `VANGOGH_API_KEY` on control **`POST`** endpoints (`POST /state`, `POST /action/lock`). If unset, `POST` runs open. Read-only endpoints (`GET /`, `GET /events`, `GET /state`) and Quiz routes (`GET /quiz/decks`, `GET /quiz/next`, `GET /quiz/media/<file>`, `POST /quiz/answer`) stay accessible without a key prompt so Safari on the iPad works one-tap behind the `tailscale0` `ufw` rule.
- **Source tracking**: Header-only via `X-VanGogh-Source` (sanitized to `[A-Za-z0-9._:-]`, max 16 chars; any `"source"` field in the JSON body is ignored).
- **Endpoints**:
  - `GET /` (or `/index.html`) → serves the static web display (`pi/web/index.html`).
  - `GET /events` → Server-Sent Events (SSE) stream pushing initial state + recent logs (`event: init`), live state updates (`event: state`), and feed entries (`event: log`).
  - `GET /state` → `{"ok": true, "mode": ..., "state": <snapshot>}` (includes `flags`, unpacked flag booleans, `notification_counts`, `active_alerts`, `active_reminder`, `last_api_source`, and `last_heartbeat_ts`).
  - `GET /quiz/decks` → lists available quiz decks (`id`, `label`, `type`, `total`, `due`, `seen`, `correct`, `wrong`, `modes`).
  - `GET /quiz/next?deck=<id>&mode=<forward|reverse>&exclude=<item_id>` → returns the next due (or least-seen) card for the selected deck and direction.
  - `POST /quiz/answer` → accepts `{"deck": ..., "item_id": ..., "correct": true|false}`, updates Leitner interval in `quiz_stats`, and returns the updated item stats.
  - `GET /quiz/media/<filename>` → traversal-safe sign-language video streaming with `Accept-Ranges: bytes` and HTTP `206 Partial Content` support (for iPadOS Safari `<video>` looping).
  - `POST /state` → applies known boolean flags via `BoxState.apply_flags()`, updates `last_api_source`, logs `[API:<source>]`, triggers `on_flags_changed(changed)`, and returns `{"ok": true, "source": ..., "changed": ..., "state": <snapshot>}`.
  - `POST /action/lock` → fires a momentary pulse on GPIO 13 (`KeypadBridge.pulse_lock()`, via the PC817 optocoupler) to trigger the keypad lock command without touching latched flags. Uses the same `X-VanGogh-Key` auth and `X-VanGogh-Source` header tracking.

## Apple Shortcuts Pattern

Keep the Pi URL and `X-VanGogh-Key` in **one** master shortcut (`VanGogh API`) instead of duplicating API actions across every shortcut.

- **Master shortcut (`VanGogh API`)**:
  1. Accepts **Shortcut Input** as a Dictionary with:
     - `source` (Text, optional, default `"shortcut"`) → sent as the `X-VanGogh-Source` header
     - `body` (Dictionary, optional) → JSON flag payload (e.g., `{"cochlear": true}`)
     - `method` (Text, optional, default `"POST"`) → `"POST"` or `"GET"`
  2. Sets headers `X-VanGogh-Key`, `X-VanGogh-Source`, and `Content-Type: application/json`.
  3. Sends `body` using **Request Body: File** so Apple Shortcuts serializes arbitrary nested Dictionaries cleanly as JSON.
  4. Parses the response with **Get Dictionary from Input** and returns it via **Stop and Output**.
- **Caller shortcuts** (2 actions each):
  1. **Dictionary** with `source` (e.g., `"cochlear-btn"`) and nested `body` Dictionary (e.g., `cochlear: true`).
  2. **Run Shortcut** → `VanGogh API`, passing that Dictionary as Input.

## Environment Configuration (`/etc/vangogh-box/env`)

Loaded by `bin/dev-tmux.sh` and by `pi/app.py` when running as root (`os.geteuid() == 0`). Do **not** commit this file or expose `VANGOGH_API_KEY`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `VANGOGH_API_KEY` | *(unset / open)* | Shared secret for `X-VanGogh-Key` |
| `VANGOGH_API_HOST` | `0.0.0.0` | API bind address |
| `VANGOGH_API_PORT` | `8787` | API listen port |
| `VANGOGH_PIXEL_COUNT` | `8` | NeoPixel LED count |
| `VANGOGH_PIXEL_PIN` | `18` | BCM GPIO pin for NeoPixels |
| `VANGOGH_PIXEL_RGBW` | `true` | Set `false` for plain 3-channel RGB strips (default `true` = `SK6812_STRIP_GRBW` for Adafruit #2868) |
| `VANGOGH_HALL_PIN` | `27` | BCM GPIO pin for Hall sensor (coffee coaster) |
| `VANGOGH_DISABLE_HALL` | `false` | Set `1`/`true`/`yes`/`on` to force Hall dry-run |
| `VANGOGH_MEETING_PIN` | `4` | BCM GPIO pin for `in_meeting` toggle button |
| `VANGOGH_DISABLE_MEETING` | `false` | Set `1`/`true`/`yes`/`on` to force meeting button dry-run |
| `VANGOGH_RUNNING_LED_PIN` | `17` | BCM GPIO pin for app-running status LED |
| `VANGOGH_SHUTDOWN_PIN` | `22` | BCM GPIO pin for hold-to-shutdown button |
| `VANGOGH_SHUTDOWN_HOLD_SEC` | `2.0` | Seconds to hold shutdown button before `systemctl poweroff` |
| `VANGOGH_DISABLE_CONTROLS` | `false` | Set `1`/`true`/`yes`/`on` to force running LED & shutdown button dry-run |
| `VANGOGH_ROGER_RELAY_PIN` | `5` | BCM GPIO pin for Relay 1 (Roger base power, follows `roger`) |
| `VANGOGH_AUX_RELAY_PIN` | `6` | BCM GPIO pin for Relay 2 (follows `aux_relay`) |
| `VANGOGH_RELAY_ACTIVE_HIGH` | `false` | Set `1`/`true`/`yes`/`on` if 2-relay jumper is set to active-high |
| `VANGOGH_DISABLE_RELAYS` | `false` | Set `1`/`true`/`yes`/`on` to force 2-relay dry-run |
| `VANGOGH_LOCK_PIN` | `13` | BCM GPIO pin for keypad lock optocoupler (PC817) |
| `VANGOGH_LOCK_PULSE_SEC` | `0.15` | Momentary pulse duration (seconds) for keypad lock |
| `VANGOGH_DISABLE_KEYPAD` | `false` | Set `1`/`true`/`yes`/`on` to force keypad bridge dry-run |
| `VANGOGH_KP_DISMISS_PIN` | `16` | BCM GPIO pin for keypad → Pi dismiss alerts / reminder pulse |
| `VANGOGH_KP_MEETING_OFF_PIN` | `20` | BCM GPIO pin for keypad → Pi meeting light off pulse |
| `VANGOGH_KP_ALIVE_PIN` | `19` | BCM GPIO pin for keypad → Pi proof-of-life activity pulse |
| `VANGOGH_KP_ROGER_PIN` | *(unset / disabled)* | Optional BCM GPIO pin for keypad → Pi `roger` toggle pulse |
| `VANGOGH_DISABLE_KEYPAD_IN` | `false` | Set `1`/`true`/`yes`/`on` to force keypad input bridge dry-run |
| `VANGOGH_ANCS_BACKEND` | `xiao` | ANCS backend selector: `xiao` (USB serial) or `bluez` (onboard Pi BLE via `dbus-fast`) |
| `VANGOGH_XIAO_PORT` | Seeed by-id path | Override serial device path for XIAO (when backend is `xiao`) |
| `VANGOGH_BLE_ADAPTER` | `hci0` | BlueZ adapter name (when backend is `bluez`) |
| `VANGOGH_BLE_NAME` | `VanGogh-Box` | Advertised Bluetooth device name (when backend is `bluez`) |
| `VANGOGH_BLE_MAC` | *(unset / any)* | Optional iPhone MAC filter (when backend is `bluez`) |
| `VANGOGH_SOUND_DEVICE` | `plughw:CARD=B100,DEV=0` | ALSA capture device for local USB mic (`SoundMonitor`) |
| `VANGOGH_SOUND_SPIKE_DB` | `15.0` | dB jump above rolling median noise floor to log a spike |
| `VANGOGH_SOUND_MIN_DBFS` | `-22.0` | Minimum loudness (dBFS) required to log a spike |
| `VANGOGH_SOUND_COOLDOWN_SEC` | `3.0` | Minimum seconds between consecutive spike log lines |
| `VANGOGH_DISABLE_SOUND` | `false` | Set `1`/`true`/`yes`/`on` to disable `SoundMonitor` |
| `VANGOGH_PUSHOVER_USER` | *(unset / disabled)* | Pushover User Key for Apple Watch/iOS push alerts (keep out of Git) |
| `VANGOGH_PUSHOVER_TOKEN` | *(unset / disabled)* | Pushover Application API Token (keep out of Git) |
| `VANGOGH_DB_PATH` | `/var/lib/vangogh-box/state.db` | SQLite WAL persistence path (kept outside Git) |
| `VANGOGH_DB_RETENTION_DAYS` | `30` | Maximum age (days) for rows in `events` |
| `VANGOGH_DB_MAX_ROWS` | `10000` | Maximum row count kept in `events` |
| `VANGOGH_DISABLE_DB` | `false` | Set `1`/`true`/`yes`/`on` to disable SQLite persistence |
| `VANGOGH_QUIZ_DATA_DIR` | `pi/quiz_data` | Directory containing JSON Q&A quiz decks (e.g., `nato.json`) |
| `VANGOGH_QUIZ_MEDIA_DIR` | `/var/lib/vangogh-box/quiz_media/signs` | Directory containing sign-language clips (`signs.json` optional) |

## Development & Operations

```bash
# Start/restart in root tmux session 'vangogh' and attach full-screen
bin/dev-tmux.sh start

# Attach full-screen to existing session (detaches smaller clients)
bin/dev-tmux.sh attach

# Check systemd, tmux, and port 8787 listener
bin/dev-tmux.sh status

# Tail runtime log (/tmp/vangogh-tmux.log)
bin/dev-tmux.sh logs

# Stop systemd unit, tmux session, and any stray app.py process
bin/dev-tmux.sh stop
```

Full-screen sizing in `bin/dev-tmux.sh`:
- Creates the detached session with your current terminal dimensions (`tput cols` × `tput lines`, fallback `120×40`) instead of tmux's default `80×24`.
- Applies `window-size latest`, `aggressive-resize on`, and `status off` on the `vangogh` session so the Textual TUI fills the entire viewport with no tmux status bar stealing a row.
- Writes a clean `/tmp/vangogh-run.sh` launcher script and runs `app.py` with **both stdout and stderr attached directly to the tmux PTY** (no `tee` pipe and no `2>>` redirect), because Textual needs native TTY access for full-screen rendering and `SIGWINCH` resizing.
- Records launcher start/exit timestamps and exit codes to `/tmp/vangogh-tmux.log`.
- Uses `tmux attach -d -t vangogh` so attaching from a larger terminal detaches older smaller clients and owns the full viewport. Press `Ctrl-b d` to detach at any time.

## TUI Key Bindings

- `q` — Quit cleanly
- `c` — Clear the event feed log
- `r` — Reset all transient flags (those with a TTL in `FLAG_SPECS`)
- `a` — Acknowledge/dismiss the active reminder (resets `reminder` and clears `active_reminder`)
- `u` — Clear unread notification flags (`unread_text`, `missed_call`, `voicemail`, `apple_mail`, `outlook_mail`, `teams_msg`, `google_chat`) and reset their counts to `0`

## Repository Hygiene

- `.gitignore` excludes `__pycache__/`, `*.pyc`, `.venv`, and `.idea` so Python bytecode generated under `sudo` isn't tracked by Git.
- If bytecode was previously committed on the Pi, run `sudo rm -rf pi/__pycache__ pi/widgets/__pycache__` and `git rm -r --cached pi/__pycache__ pi/widgets/__pycache__`.
- Avoid needlessly modifying `bin/dev-tmux.sh`; whenever it is edited, verify its executable bit stays `100755` on disk and in Git (`git ls-files -s bin/dev-tmux.sh`).

## Firewall Hardening (`ufw`)

Restrict the State API (`8787/tcp`) to the Tailscale interface while keeping SSH reachable:

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow in on tailscale0 to any port 8787 proto tcp
sudo ufw allow ssh
# Optional: restrict SSH to Tailscale only (confirm Tailscale SSH works first!)
# sudo ufw allow in on tailscale0 to any port 22 proto tcp
# sudo ufw delete allow ssh
sudo ufw enable
sudo ufw status verbose
```

## Hardware & Power Wiring

- **Power supply**: Single Anker supply rated for Raspberry Pi 4 powers the Pi, the Roger base, and a USB-to-barrel 5V adapter feeding the NeoPixel strip and Hall-effect sensor.
- **Common ground**: The Seeed XIAO nRF52840 Sense, Raspberry Pi, NeoPixel strip, Hall sensor, all 6 relays (hobby boards), and keypad extension share a common ground.
- **Relays & optocouplers**:
  - **2-relay hobby board (5V coil / 3.3V logic, Pi-controlled, active-low, `JD-VCC`/`RY-VCC`–`VCC` bridge OFF — `JD-VCC`/`RY-VCC` = external `5V`, `VCC` = Pi `3.3V`, `GND` = common ground; `IN1`/`IN2` measured `~3.05V` idle)**: Moved off the XIAO onto pull-up **GPIO 5** (IN1 / Relay 1: Roger base power, mirrors `roger`) and **GPIO 6** (IN2 / Relay 2: `aux_relay`), so both relays stay safely **OFF** during Pi boot. The relay switches **power** to the Roger base only; the 3.5mm audio path is independent of the relay circuit.
  - **Roger 3-way manual override switch (`ON–OFF–ON` SPDT center-off, `0.265"` hole)**: Wired on the **load side** (5V power feeding the Roger base, bypassing `GPIO 5`): `COM` → Roger `+5V`, Throw 1 (`AUTO`) → Relay `NO` (with Relay `COM` on `5V`), Center (`OFF`) → open, Throw 2 (`FORCE ON`) → `5V` directly.
  - **Keypad switching (PC817 optocoupler + physical lock button)**: Replaced the former 4-relay board for keypad communication (isolated connect-to-ground closure). A dedicated `22 mm` (`40 mm` cap) mushroom button connects directly to the Adafruit keypad `LOCK`/`GND` lines in parallel with the PC817 output (no Pi GPIO needed).
- **Audio & USB path**: Computer → USB hub → USB-to-3.5mm adapter → 3.5mm splitter → Roger base audio-in. The Adafruit keypad connects to the computer through the same USB hub.
- **Pi GPIO**:
  - **GPIO 18**: NeoPixels (8-LED Adafruit **#2868** RGBW Natural White ~4500K stick, `SK6812_STRIP_GRBW`, mounted vertically `0.40" × 2.00"` on the 6" × 4" faceplate next to eight `1.22" × 0.16"` horizontal label slots).
  - **GPIO 27**: Hall-effect sensor (pull-up, custom magnetic coffee coaster).
  - **GPIO 4**: `in_meeting` toggle push button (`22 mm` hole / `40 mm` cap mushroom button; internal pull-up; wire button **GPIO 4 ↔ GND**; confirm 1-Wire `dtoverlay=w1-gpio` is disabled in `/boot/firmware/config.txt`).
  - **GPIO 17**: Application-running status LED (`0.2262"` hole; HIGH while `VanGoghConsole`/`VanGoghDaemon` is running, LOW on clean shutdown; wire with a 220Ω–330Ω resistor to GND).
  - **3.3V rail**: Hardwired device-powered LED (`0.2262"` hole; 3.3V → resistor → LED → GND; no software control).
  - **GPIO 22**: Full Raspberry Pi shutdown button (`0.6325"` hole; tucked beneath the NeoPixel column; internal pull-up; wire button **GPIO 22 ↔ GND**; hold `2.0s` to avoid accidental taps and trigger `systemctl poweroff`). Optional: `dtoverlay=gpio-shutdown,gpio_pin=22` can be used instead if shutdown should work even when the app isn't running.
  - **GPIO 5**: Relay 1 (active-low, pull-up at boot) — Roger base power (mirrors `roger`).
  - **GPIO 6**: Relay 2 (active-low, pull-up at boot) — auxiliary relay (mirrors `aux_relay`).
  - **GPIO 13**: Keypad `lock` output (default pull-down at boot) driving a **PC817** DIP-4 optocoupler (`Pin 1` ← GPIO 13 via `330Ω`, `Pin 2` ← Pi GND; `Pin 4` → keypad `LOCK` input, `Pin 3` → keypad `GND`; momentary `0.15s` active-high pulse via `POST /action/lock`; keep as plain digital I/O).
  - **GPIO 16, 20, 19**: Keypad → Pi optically isolated pulse inputs via reversed **PC817** optocouplers driven active-LOW by the **Adafruit PCF8574 (`#5545`)** open-drain expander (PCF8574 `VCC` → `330Ω` → Pin 1 `+`, PCF8574 pin `0`/`1`/`2` → Pin 2 `-`; Pi GPIO w/ internal `pull_up=True` → Pin 4, Pi `GND` → Pin 3): `16` = dismiss reminder / alerts, `20` = `in_meeting` off, `19` = proof-of-life activity pulse. *(Optional `roger` toggle pin removed to save physical space.)*
  - **GPIO 12**: Reserved spare **Pi → keypad** optically isolated output (input to the keypad; PC817 `Pin 1` ← GPIO 12 via `330Ω`, `Pin 2` ← Pi GND; `Pin 4` → keypad input, `Pin 3` → keypad `GND`; unassigned in software; keep as plain digital I/O since hardware `PWM0` is used on `GPIO 18` for NeoPixels).
- **Breakout & Protoboard Wire-Color Map** (**CZH-LABS D-1133** HAT on Pi + **ElectroCookie** protoboard with blue 2-pin 5V power jack at bottom and red 4-channel 3.3V ↔ 5V logic-level shifter):
  - **Power / Ground**: Red (ElectroCookie) = external **5V** (HV side); White = **3.3V** from Pi (LV side); Black = **GND**.
  - **7-pin header** (Pi HAT ↔ ElectroCookie; GND leftmost, 3.3V rightmost):
    - White = `3.3V`; Black = `GND`
    - Pi HAT Blue #1 = `GPIO 4` (`in_meeting` button) → Green on ElectroCookie
    - Pi HAT Blue #2 = `GPIO 17` (app-running LED) → Blue on ElectroCookie
    - Pi HAT Red #1 = `GPIO 18` (NeoPixels) → 3.3V ↔ 5V level shifter
    - Pi HAT Red #2 = `GPIO 27` (Hall-effect coffee coaster) → 3.3V ↔ 5V level shifter
    - Pi HAT Red #3 = `GPIO 22` (hold-to-shutdown button)
  - **4-pin header** (upper cluster on Pi HAT):
    - 2 Green jumpers = `GPIO 5` & `GPIO 6` (2-relay board)
    - 2 Yellow jumpers = `GPIO 12` & `GPIO 13` (keypad communicator pins)
- **Enclosure**: Custom handcrafted, ventilated wood box (RF-transparent for BLE; keep the XIAO antenna clear of metal brackets or relay boards).

## Open Deployment & Verification Tasks

- End-to-end test: `POST /state` with `X-VanGogh-Key` and `X-VanGogh-Source` for `cochlear`, plus live XIAO ANCS/status serial events (incoming call, missed call, voicemail, unread text, Apple Mail, Outlook, Teams).
- `bin/dev-tmux.sh` automatically stops `vangogh-box.service` before starting the Textual TUI (`app.py`).
- Install headless auto-start on the Pi:
  ```bash
  sudo cp bin/vangogh-box.service /etc/systemd/system/vangogh-box.service
  sudo systemctl daemon-reload
  sudo systemctl enable --now vangogh-box.service
  ```
- Day-to-day commands:
  ```bash
  # Update headless service after git pull
  sudo systemctl restart vangogh-box
  # Tail headless logs
  sudo journalctl -u vangogh-box -f
  # Switch to Textual TUI for debugging (stops vangogh-box.service automatically)
  ./bin/dev-tmux.sh start
  # Return to headless after debugging
  ./bin/dev-tmux.sh stop && sudo systemctl start vangogh-box
  ```
- ~~Harden network with `ufw` (restrict port `8787` to `tailscale0`).~~ *(Done)*

## Documentation Policy

Keep `README.md`, `pi/README.md`, and `xiao/README.md` in sync with the codebase whenever modules, flags, interfaces, or operational workflows change. Review and update documentation before presenting any new or modified code.
