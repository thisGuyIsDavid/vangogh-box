from app.utils import is_running_on_rpi
import time

if is_running_on_rpi():
    from rpi_ws281x import PixelStrip, Color
else:
    from app.utils.GPIOZeroTest import PixelStrip, Color


class Neopixel:

    def __init__(self, pin_number: int, pixel_count: int):
        self.pin_number = pin_number
        self.pixel_count = pixel_count
        self.strip = PixelStrip(
            pixel_count,
            pin_number,
            800000, #   LED_FREQ_HZ
            10,    #   LED_DMA
            False, #   LED_INVERT
            255, #   LED_BRIGHTNESS
            0 #   LED_CHANNEL
        )
        self.strip.begin()

    def setup(self):
        pass

    def color_wipe(self, color, wait_ms=50):
        """Wipe color across display a pixel at a time."""
        for i in range(self.strip.numPixels()):
            self.strip.setPixelColor(i, color)
            self.strip.show()
            time.sleep(wait_ms / 1000.0)

    def off(self):
        self.color_wipe(Color(0, 0, 0), 10)

    @staticmethod
    def wheel(pos):
        """Generate rainbow colors across 0-255 positions."""
        if pos < 85:
            return Color(pos * 3, 255 - pos * 3, 0)
        elif pos < 170:
            pos -= 85
            return Color(255 - pos * 3, 0, pos * 3)
        else:
            pos -= 170
            return Color(0, pos * 3, 255 - pos * 3)

    def rainbow(self, wait_ms=20, iterations=1):
        """Draw rainbow that fades across all pixels at once."""
        for j in range(256 * iterations):
            for i in range(self.strip.numPixels()):
                self.strip.setPixelColor(i, self.wheel((i + j) & 255))
            self.strip.show()
            time.sleep(wait_ms / 1000.0)


# Main program logic follows:
if __name__ == '__main__':
    # Process arguments
    x = Neopixel(
        pin_number=18,
        pixel_count=7
    )
    x.rainbow()

