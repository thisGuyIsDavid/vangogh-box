# Van Gogh Box

Raspberry Pi–based alert and device-state console that tracks real-world household and personal signals (incoming/missed phone calls, unread texts, voicemails, emails, Teams messages, coffee coaster Hall sensor, cochlear implant status, and XIAO serial/BLE health), drives a physical NeoPixel indicator strip, and renders a color-coded, headless-friendly Textual TUI (`VanGoghConsole`).

## Architecture & Repository Layout

Hardware, serial, API, state, watchdog, and UI logic stay separated into dedicated modules:

- `pi/state.py` — Single source of truth for flags (`FLAG_SPECS`, `FLAG_KEYS`, `FLAG_LABELS`, `FLAG_TTLS`), `NOTIFICATION_KEYS`, `yn()` formatting helper, and the `BoxState` dataclass (including `serial_alive` property sync, `mark_heartbeat()`, and `notification_counts`).
- `pi/app.py` — `VanGoghConsole` Textual TUI entrypoint coordinating all subsystems, dynamic mode-colored `#banner`, signal-safe shutdown, watchdog ticks, and cross-thread log/UI updates.
- `pi/api_server.py` — `StateApiServer` asyncio HTTP server on port `8787` (`GET /state`, `POST /state`) with HMAC-verified `X-VanGogh-Key` auth and header-only `X-VanGogh-Source` tracking.
- `pi/serial_xiao.py` — `XiaoSerialReader` reading JSON-line ANCS/status/heartbeat events from a Seeed XIAO nRF52840 Sense over USB (`serial_asyncio`, 115200 baud), classifying incoming calls, missed calls, voicemails, unread texts, Apple Mail, Outlook, and Teams messages.
- `pi/pixels.py` — `PixelController` and `PixelConfig` driving NeoPixels on GPIO 18 via `rpi_ws281x`, with automatic dry-run fallback when hardware isn't available.
- `pi/gpio_hall.py` — `HallSensorBridge` and `HallConfig` mapping a pull-up Hall-effect sensor on GPIO 27 (`gpiozero`, custom magnetic coffee coaster) into `coffee` on the UI thread.
- `pi/watchdog.py` — `StateWatchdog` expiring transient flags based on `FLAG_TTLS` without touching latched flags.
- `pi/widgets/` — Textual widgets: `CountBar` (`counts.py`, large bold `Digits` readout bar below `#banner`), color-coded `FlagRack` (`flags.py`, showing `YES (N)` counts for notification flags), `PreviewBox` (`previews.py`, showing alert type, sender name, and message preview for active ANCS alerts), and single-tag color-coded `AlertFeed` (`feed.py`), exported from `__init__.py`.
- `xiao/` — CircuitPython ANCS bridge firmware (`code.py`) for the Seeed XIAO nRF52840 Sense. See [`xiao/README.md`](xiao/README.md).
- `bin/dev-tmux.sh` — Lifecycle launcher script (`start|restart|attach|stop|status|logs`) running under a root `tmux` session named `vangogh`.

See [`pi/README.md`](pi/README.md) for module-level interfaces, callback contracts, ANCS classification rules, UI color coding, and NeoPixel mode priority.

## State Registry (`pi/state.py`)

| Key | Label | Default | TTL | Source |
| --- | --- | --- | --- | --- |
| `ringing` | `RINGING` | `False` | `30s` (transient) | XIAO ANCS incoming call events, HTTP API |
| `coffee` | `COFFEE` | `False` | `120s` (transient) | GPIO 27 Hall sensor (coffee coaster), HTTP API |
| `in_meeting` | `MEETING` | `False` | Latch (no TTL) | HTTP API (iOS/iPadOS Shortcut / Focus), planned Pi button |
| `cochlear` | `COCHLEAR` | `False` | Latch (no TTL) | HTTP API |
| `unread_text` | `TEXT` | `False` | Latch (no TTL) | XIAO ANCS SMS/iMessage events, HTTP API |
| `missed_call` | `MISSED` | `False` | Latch (no TTL) | XIAO ANCS missed call events, HTTP API |
| `voicemail` | `VOICEMAIL` | `False` | Latch (no TTL) | XIAO ANCS voicemail events, HTTP API |
| `apple_mail` | `MAIL` | `False` | Latch (no TTL) | XIAO ANCS Apple Mail events, HTTP API |
| `outlook_mail` | `OUTLOOK` | `False` | Latch (no TTL) | XIAO ANCS Outlook email events, HTTP API |
| `teams_msg` | `TEAMS` | `False` | Latch (no TTL) | XIAO ANCS Teams message events, HTTP API |
| `serial_alive` | `XIAO` | `False` | Latch (no TTL) | `XiaoSerialReader` |
| `ble_connected` | `BLE` | `False` | Latch (no TTL) | `XiaoSerialReader` |

`BoxState.serial_alive` is a property backed by `BoxState.flags["serial_alive"]`, so direct reads/writes in `XiaoSerialReader` stay synchronized with `FlagRack`, `PixelController`, and `GET /state`. `BoxState.mark_heartbeat(mono_ts, wall_ts=None)` updates `last_heartbeat_mono`, `last_heartbeat_ts`, and sets `serial_alive` to `True`. `BoxState.notification_counts` tracks per-category arrival/current counts for `unread_text`, `missed_call`, `voicemail`, `apple_mail`, `outlook_mail`, and `teams_msg`, shown in `FlagRack` as `YES (N)` when active; 30-second XIAO `heartbeat` snapshots reconcile these counts against the phone's current alerts via `sync_notifications()`. `BoxState.active_alerts` stores active ANCS alert previews (`id`, `kind`, `label`, `name`, `preview`, `ts`) displayed in `PreviewBox` and included in `GET /state`.

## HTTP State API (`pi/api_server.py`)

- **Bind**: `VANGOGH_API_HOST` (default `0.0.0.0`), `VANGOGH_API_PORT` (default `8787`).
- **Auth**: `X-VanGogh-Key` header verified with `hmac.compare_digest` against `VANGOGH_API_KEY`. If unset, the server runs open.
- **Source tracking**: Header-only via `X-VanGogh-Source` (sanitized to `[A-Za-z0-9._:-]`, max 16 chars; any `"source"` field in the JSON body is ignored).
- **Endpoints**:
  - `GET /state` → `{"ok": true, "state": <snapshot>}` (includes `flags`, unpacked flag booleans, `notification_counts`, `last_api_source`, and `last_heartbeat_ts`).
  - `POST /state` → applies known boolean flags via `BoxState.apply_flags()`, updates `last_api_source`, logs `[API:<source>]`, triggers `on_flags_changed(changed)`, and returns `{"ok": true, "source": ..., "changed": ..., "state": <snapshot>}`.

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
| `VANGOGH_HALL_PIN` | `27` | BCM GPIO pin for Hall sensor (coffee coaster) |
| `VANGOGH_DISABLE_HALL` | `false` | Set `1`/`true`/`yes`/`on` to force Hall dry-run |
| `VANGOGH_XIAO_PORT` | Seeed by-id path | Override serial device path for XIAO |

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
- `u` — Clear unread notification flags (`unread_text`, `missed_call`, `voicemail`, `apple_mail`, `outlook_mail`, `teams_msg`) and reset their counts to `0`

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
- **Relays (6 total, hobby boards with onboard protection—no bare coils)**:
  - **2-relay board**: Controlled by the Seeed XIAO nRF52840 Sense.
  - **4-relay board**: Controlled by the Adafruit keypad extension.
  - The relay switches **power** to the Roger base only; the 3.5mm audio path is independent of the relay circuit.
- **Audio & USB path**: Computer → USB hub → USB-to-3.5mm adapter → 3.5mm splitter → Roger base audio-in. The Adafruit keypad connects to the computer through the same USB hub.
- **Pi GPIO**: NeoPixels on GPIO 18 (8 LEDs); Hall-effect sensor on GPIO 27 (pull-up, custom magnetic coffee coaster). A physical push button wired to a spare Pi GPIO pin is planned to toggle `in_meeting`.
- **Enclosure**: Custom handcrafted, ventilated wood box (RF-transparent for BLE; keep the XIAO antenna clear of metal brackets or relay boards).

## Open Deployment & Verification Tasks

- End-to-end test: `POST /state` with `X-VanGogh-Key` and `X-VanGogh-Source` for `cochlear`, plus live XIAO ANCS/status serial events (incoming call, missed call, voicemail, unread text, Apple Mail, Outlook, Teams).
- ~~Harden network with `ufw` (restrict port `8787` to `tailscale0`).~~ *(Done)*
- Transition from `bin/dev-tmux.sh` to a `systemd` unit running on `tty1`.

## Documentation Policy

Keep `README.md`, `pi/README.md`, and `xiao/README.md` in sync with the codebase whenever modules, flags, interfaces, or operational workflows change. Review and update documentation before presenting any new or modified code.
