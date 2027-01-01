import time
import board
import digitalio
import adafruit_pcf8574
from adafruit_debouncer import Debouncer

i2c = board.STEMMA_I2C()
pcf = adafruit_pcf8574.PCF8574(i2c)  # default I2C address 0x20


class PulseOutput:
    """Non-blocking active-LOW sink output for PC817 channels (PCF8574 pins 0, 1, 2)."""

    def __init__(self, pin_number: int, pulse_sec: float = 0.15, cooldown_sec: float = 0.0):
        self.pin_number = pin_number
        self.pulse_sec = pulse_sec
        self.cooldown_sec = cooldown_sec
        self._pin = pcf.get_pin(pin_number)
        self._pin.switch_to_output(value=True)  # HIGH = idle OFF (open-drain)
        self._off_at = None
        self._last_trigger = None

    def trigger(self) -> bool:
        now = time.monotonic()
        if self._off_at is not None:
            return False  # pulse already active
        if (
            self.cooldown_sec > 0
            and self._last_trigger is not None
            and (now - self._last_trigger) < self.cooldown_sec
        ):
            return False
        self._pin.value = False  # LOW = sink current -> PC817 ON
        self._off_at = now + self.pulse_sec
        self._last_trigger = now
        return True

    def update(self) -> None:
        if self._off_at is not None and time.monotonic() >= self._off_at:
            self._pin.value = True  # back to idle OFF
            self._off_at = None


def get_button(pin_number: int) -> Debouncer:
    pin = pcf.get_pin(pin_number)
    pin.switch_to_input(pull=digitalio.Pull.UP)
    return Debouncer(pin)


# Keypad -> Pi (active-LOW sink outputs to PC817 #3, #4, #5)
out_dismiss     = PulseOutput(0, pulse_sec=0.15)                    # -> Pi GPIO 16
out_meeting_off = PulseOutput(1, pulse_sec=0.15)                    # -> Pi GPIO 20
out_alive       = PulseOutput(2, pulse_sec=0.15, cooldown_sec=2.0)  # -> Pi GPIO 19

# Pi -> Keypad (inputs pulled LOW by PC817 #1, #2)
in_lock  = get_button(3)  # <- Pi GPIO 13
in_spare = get_button(4)  # <- Pi GPIO 12

# Open pins: 5, 6, 7 (uncomment when you wire the Lock mushroom button)
# in_mushroom = get_button(5)


def update_all() -> None:
    """Service non-blocking pulse timers and debounced inputs each loop tick."""
    out_dismiss.update()
    out_meeting_off.update()
    out_alive.update()
    in_lock.update()
    in_spare.update()
    # in_mushroom.update()
