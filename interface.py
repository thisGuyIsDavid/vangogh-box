#!/usr/bin/env python3
import sys
import time
from json import JSONDecodeError

import serial
import json

USB_DEVICE = 'usb-Seeed_Seeed_XIAO_nRF52840_Sense_C741E43E1BE6F237-if00'


def stream_serial(reconnect_delay: float = 2.0) -> None:
    port = f'/dev/serial/by-id/{USB_DEVICE}'
    try:
        while True:
            try:
                with serial.Serial(port=port, baudrate=115200, timeout=1.0) as ser:
                    ser.reset_input_buffer()
                    while True:
                        raw = ser.readline()
                        if not raw:
                            continue

                        #   Raw text.
                        text: str = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                        #   Trim it.
                        text = text.strip()
                        #   Clean JSON
                        text = text.replace('\'', '"')
                        print(text, flush=True)
                        json.loads(text)
            except serial.SerialException as exc:
                print(f"[disconnected] {exc}; retrying in {reconnect_delay}s", file=sys.stderr, flush=True)
                time.sleep(reconnect_delay)
            except JSONDecodeError as json_error:
                print('JSON error.')
                print(json_error)
    except KeyboardInterrupt:
        print("\n[stopped]", file=sys.stderr)

if __name__ == "__main__":
    stream_serial()
