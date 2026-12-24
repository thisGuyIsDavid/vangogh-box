from app.utils import is_running_on_rpi

if is_running_on_rpi():
    from gpiozero import LED
else:
    from app.utils.GPIOZeroTest import LED

class OnnerOffer:
    def __init__(self, pin_number: int, **kwargs):
        self.pin_number: int = pin_number




