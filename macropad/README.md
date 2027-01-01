# `macropad/` — Adafruit MacroPad RP2040 Firmware

CircuitPython firmware running on the **Adafruit MacroPad RP2040** attached to the **Windows work laptop** (air-gapped from the Raspberry Pi). Communicates with VanGogh Box strictly through **5× PC817 DIP-4 optocouplers** connected to an **Adafruit PCF8574 I2C GPIO Expander (#5545, `0x20`)** over STEMMA QT / I2C.

## Files

- `code.py` — Main MacroPad loop: key/encoder handling, OLED labels & NeoPixel feedback, automatic rate-limited proof-of-life pulses, non-blocking `PulseOutput` servicing, and debounced Pi → keypad input actions (`send_oneshot()`).
- `breakouts.py` — `PCF8574` (`#5545`) pin definitions, non-blocking active-LOW `PulseOutput` driver (`out_dismiss`, `out_meeting_off`, `out_alive`), and debounced `Pull.UP` inputs (`in_lock`, `in_spare`).

> **Note:** `display.py` (OLED `displayio` helper) and CircuitPython libraries (`adafruit_macropad`, `adafruit_pcf8574`, `adafruit_debouncer`, `adafruit_hid`) live on the MacroPad's `CIRCUITPY` drive.

## PCF8574 (`#5545`) Pin Map

Because the PCF8574 is **open-drain** with only a weak `100 kΩ` internal pull-up, pins `0`, `1`, and `2` **sink current active-LOW** (`False` = ON, up to `20 mA` max / `10 mA` continuous recommended) while pins `3`–`7` read as pulled-up inputs (`digitalio.Pull.UP`).

| PCF8574 Pin | Direction | Role | PC817 / Pi Connection |
| --- | --- | --- | --- |
| `0` | Out (active-LOW sink) | `out_dismiss` | PC817 `#3` Pin 2 (`-`); `VCC` → `330Ω` → Pin 1 (`+`); Pi **`GPIO 16`** |
| `1` | Out (active-LOW sink) | `out_meeting_off` | PC817 `#4` Pin 2 (`-`); `VCC` → `330Ω` → Pin 1 (`+`); Pi **`GPIO 20`** |
| `2` | Out (active-LOW sink) | `out_alive` | PC817 `#5` Pin 2 (`-`); `VCC` → `330Ω` → Pin 1 (`+`); Pi **`GPIO 19`** |
| `3` | In (`Pull.UP`) | `in_lock` | PC817 `#1` Pin 4 (`C`); `GND` → Pin 3 (`E`); Pi **`GPIO 13`** |
| `4` | In (`Pull.UP`) | `in_spare` | PC817 `#2` Pin 4 (`C`); `GND` → Pin 3 (`E`); Pi **`GPIO 12`** |
| `5`–`7` | Open | Reserved | Available for future physical Lock mushroom button (`in_mushroom`) |

Keep `Keypad VCC` and `Keypad GND` completely separate from the Raspberry Pi's `GND` to preserve full optical isolation.

## MacroPad Row 1 Keys

- **`DISMISS`** (orange) — pulses `out_dismiss` (PCF8574 pin `0` → Pi `GPIO 16`)
- **`MTG OFF`** (purple) — pulses `out_meeting_off` (PCF8574 pin `1` → Pi `GPIO 20`; also fired automatically by Teams **`END`**)
- **`ALIVE`** (cyan) — manually pulses `out_alive` (PCF8574 pin `2` → Pi `GPIO 19`; also auto-pulses on key/encoder activity with a `2.0s` cooldown)

## Deployment

Copy `breakouts.py` and `code.py` onto the MacroPad's `CIRCUITPY` USB drive (keeping your existing `display.py` and `lib/` folder intact). CircuitPython reloads automatically on save.
