

class LED:

    def __init__(self, **kwargs):
        pass

    pass

class PixelStrip:
    def __init__(self,
                 num, pin, freq_hz=800000, dma=10, invert=False,
                 brightness=255, channel=0, strip_type=None, gamma=None):
        self.number_of_pixels = num
        pass

    def begin(self):
        print('Starting Pixel Strip')
        pass

    def numPixels(self):
        return self.number_of_pixels

    def setPixelColor(self, n, color):
        """Set LED at position n to the provided 24-bit color value (in RGB order).
        """
        print(f'Setting pixel {n} to color {color}')

    def show(self):
        """Update the display with the data from the LED buffer."""
        pass


def Color(red, green, blue, white=0):
    return red, green, blue, white