import time
from adafruit_macropad import MacroPad
from adafruit_hid.keycode import Keycode
from display import get_display_group
import breakouts


# Row 1 mapped to the 3 keypad -> Pi PC817 channels
base_key_assignments = [
    (0xFF8C00, 'DISMISS', [breakouts.out_dismiss]),      # -> Pi GPIO 16
    (0x800080, 'MTG OFF', [breakouts.out_meeting_off]),  # -> Pi GPIO 20
    (0x008888, 'ALIVE',   [breakouts.out_alive]),        # -> Pi GPIO 19 (manual test)
]

base_button_assignments = [
    # Encoder button (index 12)
    (0x000000, '', [Keycode.SPACE, Keycode.SPACE]),
    # Pi -> Keypad LOCK input on PCF8574 pin 3 (index 13)
    (0x800000, '', [Keycode.LEFT_GUI, Keycode.L]),
    # Pi -> Keypad SPARE input on PCF8574 pin 4 (index 14)
    (0x800000, '', []),
]

scraper_assignments = [
    # WINDOWS ----------
    (0x008888, 'MUTE',   [Keycode.LEFT_GUI, Keycode.LEFT_ALT, Keycode.K]),
    (0x800080, 'MUTE',   [Keycode.LEFT_GUI, Keycode.LEFT_ALT, Keycode.K]),
    (0x800080, 'MUTE',   [Keycode.LEFT_GUI, Keycode.LEFT_ALT, Keycode.K]),
    # TEAMS ------------
    (0x800080, 'MUTE',   [Keycode.LEFT_CONTROL, Keycode.LEFT_SHIFT, Keycode.M]),
    (0x800080, 'CAMERA', [Keycode.LEFT_CONTROL, Keycode.LEFT_SHIFT, Keycode.O]),
    (0x800080, 'END',    [Keycode.LEFT_ALT, Keycode.Q, breakouts.out_meeting_off]),
    # ZOOM -------------
    (0x000080, 'PDF',    [Keycode.LEFT_ALT, Keycode.LEFT_SHIFT, Keycode.M]),
    (0x000080, 'LINK',   [Keycode.LEFT_ALT, Keycode.LEFT_SHIFT, Keycode.L]),
    (0x000080, 'ENTER',  [Keycode.ENTER]),
]

assignments = {
    'basic': {'name': 'Basic Set', 'keys': scraper_assignments}
}


def get_key_assignments(name='basic'):
    assignment = assignments.get(name, assignments.get('basic'))
    return assignment['name'], base_key_assignments + assignment['keys'] + base_button_assignments


name, key_assignments = get_key_assignments()

# INITIALIZATION -----------------------
macropad = MacroPad()
macropad.display.auto_refresh = False
macropad.pixels.auto_write = False

group = get_display_group(macropad)
macropad.display.root_group = group
group[13].text = name

for i in range(12):
    if i < len(key_assignments):
        macropad.pixels[i] = key_assignments[i][0]
        group[i].text = key_assignments[i][1]
    else:
        macropad.pixels[i] = 0
        group[i].text = ''

macropad.keyboard.release_all()
macropad.consumer_control.release()
macropad.mouse.release_all()
macropad.stop_tone()
macropad.pixels.show()
macropad.display.refresh()

last_encoder_switch = macropad.encoder_switch_debounced.pressed
twist_knob_position = None


def send_oneshot(sequence):
    """Run a macro that has no matching release event (e.g. PCF8574 pin input)."""
    for item in sequence:
        if isinstance(item, int):
            if item >= 0:
                macropad.keyboard.press(item)
            else:
                macropad.keyboard.release(-item)
        elif isinstance(item, float):
            time.sleep(item)
        elif isinstance(item, str):
            macropad.keyboard_layout.write(item)
        elif isinstance(item, breakouts.PulseOutput):
            item.trigger()
    time.sleep(0.05)
    macropad.keyboard.release_all()


# MAIN LOOP ----------------------------
while True:
    # Service PCF8574 pulse timers and debounced Pi -> Keypad inputs
    breakouts.update_all()

    # Handle Encoder Knob
    position = macropad.encoder
    if position != twist_knob_position:
        print(position, twist_knob_position)
        twist_knob_position = position
        breakouts.out_alive.trigger()  # rate-limited activity pulse

    # Handle Encoder Switch
    macropad.encoder_switch_debounced.update()
    encoder_switch = macropad.encoder_switch_debounced.pressed

    # One-shot inputs from Pi (via PC817 #1 / #2)
    if breakouts.in_lock.fell:
        send_oneshot(key_assignments[13][2])
        continue
    if breakouts.in_spare.fell:
        send_oneshot(key_assignments[14][2])
        continue

    if encoder_switch != last_encoder_switch:
        last_encoder_switch = encoder_switch
        key_number = 12
        pressed = encoder_switch
    else:
        event = macropad.keys.events.get()
        if not event or event.key_number >= len(key_assignments):
            continue
        key_number = event.key_number
        pressed = event.pressed

    sequence = key_assignments[key_number][2]
    is_pulse = any(isinstance(item, breakouts.PulseOutput) for item in sequence)

    if pressed:
        breakouts.out_alive.trigger()  # rate-limited proof-of-life on any key press

        if key_number < 12:
            macropad.pixels[key_number] = 0xFFFFFF
            macropad.pixels.show()

        for item in sequence:
            if isinstance(item, int):
                if item >= 0:
                    macropad.keyboard.press(item)
                else:
                    macropad.keyboard.release(-item)
            elif isinstance(item, float):
                time.sleep(item)
            elif isinstance(item, str):
                macropad.keyboard_layout.write(item)
            elif isinstance(item, breakouts.PulseOutput):
                item.trigger()
    else:
        for item in sequence:
            if isinstance(item, int) and item >= 0:
                macropad.keyboard.release(item)
        macropad.consumer_control.release()
        if key_number < 12:
            macropad.pixels[key_number] = key_assignments[key_number][0]
            macropad.pixels.show()
