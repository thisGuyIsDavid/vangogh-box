# Van Gogh Box

Raspberry Pi–based alert and device-state console that tracks real-world household and personal signals (incoming/missed phone calls, door open/close, cochlear implant status, and XIAO serial/BLE health), drives a physical NeoPixel indicator strip, and renders a headless-friendly Textual TUI (`VanGoghConsole`).

## Architecture & Repository Layout

Hardware, serial, API, state, watchdog, and UI logic stay separated into dedicated modules:

- `pi/state.py` — Single source of truth for flags (`FLAG_SPECS`, `FLAG_KEYS`, `FLAG_LABELS`, `FLAG_TTLS`), `yn()` formatting helper, and the `BoxState` dataclass (including `serial_alive` property sync and `mark_heartbeat()`).
- `pi/app.py` — `VanGoghConsole` Textual TUI entrypoint coordinating all subsystems, signal-safe shutdown, watchdog ticks, and cross-thread log/UI updates.
- `pi/api_server.py` — `StateApiServer` asyncio HTTP server on port `8787` (`GET /state`, `POST /state`) with HMAC-verified `X-VanGogh-Key` auth and header-only `X-VanGogh-Source` tracking.
- `pi/serial_xiao.py` — `XiaoSerialReader` reading JSON-line ANCS/status events from a Seeed XIAO nRF52840 Sense over USB (`serial_asyncio`, 115200 baud).
- `pi/pixels.py` — `PixelController` and `PixelConfig` driving NeoPixels on GPIO 18 via `rpi_ws281x`, with automatic dry-run fallback when hardware isn't available.
- `pi/gpio_hall.py` — `HallSensorBridge` and `HallConfig` mapping a pull-up Hall-effect sensor on GPIO 27 (`gpiozero`) into `door_open` on the UI thread.
- `pi/watchdog.py` — `StateWatchdog` expiring transient flags based on `FLAG_TTLS` without touching latched flags.
- `pi/widgets/` — Textual widgets: `FlagRack` (`flags.py`) and `AlertFeed` (`feed.py`), exported from `__init__.py`.
- `bin/dev-tmux.sh` — Lifecycle launcher script (`start|restart|attach|stop|status|logs`) running under a root `tmux` session named `vangogh`.

See [`pi/README.md`](pi/README.md) for module-level interfaces, callback contracts, and NeoPixel mode priority.

## State Registry (`pi/state.py`)

| Key | Label | Default | TTL | Source |
| --- | --- | --- | --- | --- |
| `ringing` | `RINGING` | `False` | `30s` (transient) | XIAO ANCS call events, HTTP API |
| `door_open` | `DOOR` | `False` | `120s` (transient) | GPIO 27 Hall sensor, HTTP API |
| `cochlear` | `COCHLEAR` | `False` | Latch (no TTL) | HTTP API |
| `serial_alive` | `XIAO` | `False` | Latch (no TTL) | `XiaoSerialReader` |
| `ble_connected` | `BLE` | `False` | Latch (no TTL) | `XiaoSerialReader` |

`BoxState.serial_alive` is a property backed by `BoxState.flags["serial_alive"]`, so direct reads/writes in `XiaoSerialReader` stay synchronized with `FlagRack`, `PixelController`, and `GET /state`. `BoxState.mark_heartbeat(mono_ts, wall_ts=None)` updates `last_heartbeat_mono`, `last_heartbeat_ts`, and sets `serial_alive` to `True`.

## HTTP State API (`pi/api_server.py`)

- **Bind**: `VANGOGH_API_HOST` (default `0.0.0.0`), `VANGOGH_API_PORT` (default `8787`).
- **Auth**: `X-VanGogh-Key` header verified with `hmac.compare_digest` against `VANGOGH_API_KEY`. If unset, the server runs open.
- **Source tracking**: Header-only via `X-VanGogh-Source` (sanitized to `[A-Za-z0-9._:-]`, max 16 chars; any `"source"` field in the JSON body is ignored).
- **Endpoints**:
  - `GET /state` → `{"ok": true, "state": <snapshot>}`
  - `POST /state` → applies known boolean flags via `BoxState.apply_flags()`, updates `last_api_source`, logs `[API:<source>]`, triggers `on_flags_changed(changed)`, and returns `{"ok": true, "source": ..., "changed": ..., "state": <snapshot>}`.

## Environment Configuration (`/etc/vangogh-box/env`)

Loaded by `bin/dev-tmux.sh` and by `pi/app.py` when running as root (`os.geteuid() == 0`). Do **not** commit this file or expose `VANGOGH_API_KEY`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `VANGOGH_API_KEY` | *(unset / open)* | Shared secret for `X-VanGogh-Key` |
| `VANGOGH_API_HOST` | `0.0.0.0` | API bind address |
| `VANGOGH_API_PORT` | `8787` | API listen port |
| `VANGOGH_PIXEL_COUNT` | `8` | NeoPixel LED count |
| `VANGOGH_PIXEL_PIN` | `18` | BCM GPIO pin for NeoPixels |
| `VANGOGH_HALL_PIN` | `27` | BCM GPIO pin for Hall sensor |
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
- Writes a clean `/tmp/vangogh-run.sh` launcher script (avoiding nested `printf '%q'` escaping issues in `tmux new-session`) and runs `app.py` directly on the tmux PTY without piping stdout through `tee`, so Textual receives native terminal sizing and `SIGWINCH` resizes cleanly.
- Records start/exit timestamps, exit codes, and stderr to `/tmp/vangogh-tmux.log`.
- Uses `tmux attach -d -t vangogh` so attaching from a larger terminal detaches older smaller clients and owns the full viewport. Press `Ctrl-b d` to detach at any time.

## TUI Key Bindings

- `q` — Quit cleanly
- `c` — Clear the event feed log
- `r` — Reset all transient flags (those with a TTL in `FLAG_SPECS`)

## Open Deployment & Verification Tasks

- End-to-end test: `POST /state` with `X-VanGogh-Key` and `X-VanGogh-Source` for `cochlear`, plus live XIAO ANCS/status serial events.
- Harden network with `ufw` (restrict port `8787` to `tailscale0`).
- Transition from `bin/dev-tmux.sh` to a `systemd` unit running on `tty1`.

## Documentation Policy

Keep `README.md` and `pi/README.md` in sync with the codebase whenever modules, flags, interfaces, or operational workflows change. Review and update documentation before presenting any new or modified code.
