"""Asyncio NeoPixel indicator strip controller driven by BoxState."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import math
from typing import Any

from state import BoxState

RGB = tuple[int, int, int]
OnPixelLog = Callable[[str], None]


@dataclass(frozen=True)
class PixelConfig:
    """Hardware and animation configuration for the NeoPixel strip."""

    pin: int = 18  # BCM GPIO pin (18 = PWM0, 12/13/18/21 depending on channel)
    count: int = 8
    brightness: int = 64  # 0..255 for rpi_ws281x
    freq_hz: int = 800_000
    dma: int = 10
    invert: bool = False
    channel: int = 0
    frame_interval: float = 0.05
    dry_run: bool = False


class _HardwareStrip:
    """Thin adapter around rpi_ws281x.PixelStrip so hardware calls stay isolated."""

    def __init__(self, config: PixelConfig) -> None:
        from rpi_ws281x import Color, PixelStrip  # type: ignore[import-not-found]

        self._color = Color
        self._strip = PixelStrip(
            config.count,
            config.pin,
            config.freq_hz,
            config.dma,
            config.invert,
            config.brightness,
            config.channel,
        )
        self._strip.begin()

    def fill(self, color: RGB) -> None:
        packed = self._color(*color)
        for i in range(self._strip.numPixels()):
            self._strip.setPixelColor(i, packed)
        self._strip.show()

    def set_frame(self, colors: list[RGB]) -> None:
        for i, color in enumerate(colors):
            self._strip.setPixelColor(i, self._color(*color))
        self._strip.show()

    def clear(self) -> None:
        off = self._color(0, 0, 0)
        for i in range(self._strip.numPixels()):
            self._strip.setPixelColor(i, off)
        self._strip.show()


class PixelController:
    """Drives NeoPixel cues from BoxState changes without blocking the asyncio loop."""

    def __init__(
        self,
        state: BoxState,
        config: PixelConfig | None = None,
        on_log: OnPixelLog | None = None,
    ) -> None:
        self.state = state
        self.config = config or PixelConfig()
        self.on_log = on_log

        self._strip: _HardwareStrip | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._dirty_event = asyncio.Event()
        self._last_mode: str = ""
        self._last_logged_mode: str = ""
        self._frame: int = 0
        self.backend: str = "dry-run"

    @property
    def current_mode(self) -> str:
        """Return the highest-priority indicator mode for the current BoxState."""
        return self._select_mode()

    def start(self) -> asyncio.Task[None]:
        """Initialize hardware (with dry-run fallback) and start the animation task."""
        if not self.config.dry_run:
            try:
                self._strip = _HardwareStrip(self.config)
                self.backend = f"rpi_ws281x(gpio={self.config.pin})"
                self._log(
                    f"[PIXELS] Initialized {self.config.count} LEDs on GPIO {self.config.pin} "
                    f"(brightness={self.config.brightness})"
                )
            except Exception as exc:
                self._strip = None
                self.backend = f"dry-run({type(exc).__name__})"
                self._log(f"[PIXELS] Hardware unavailable ({exc}); running in dry-run mode")
        else:
            self.backend = "dry-run(config)"
            self._log(f"[PIXELS] Dry-run enabled ({self.config.count} LEDs)")

        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop(), name="pixel-controller")
        return self._task

    async def stop(self) -> None:
        """Cancel the animation task and clear the LED strip."""
        self._stop_event.set()
        self._dirty_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._clear_strip()

    def notify_flags_changed(self, changed: dict[str, Any] | None = None) -> None:
        """Wake the animation task immediately after BoxState changes."""
        _ = changed
        self._dirty_event.set()

    def _log(self, message: str) -> None:
        if self.on_log is not None:
            self.on_log(message)

    def _clear_strip(self) -> None:
        if self._strip is not None:
            try:
                self._strip.clear()
            except Exception:
                pass

    def _select_mode(self) -> str:
        flags = self.state.flags
        # Priority: ringing > coffee > in_meeting > reminder > cochlear > connected > serial_only > standby.
        if flags.get("ringing", False):
            return "ALERT:RINGING"
        if flags.get("coffee", False):
            return "ALERT:COFFEE"
        if flags.get("in_meeting", False):
            return "IN:MEETING"
        if flags.get("reminder", False):
            return "REMINDER"
        if flags.get("cochlear", False):
            return "COCHLEAR:ON"
        if flags.get("ble_connected", False) and flags.get("serial_alive", False):
            return "CONNECTED"
        if flags.get("serial_alive", False):
            return "SERIAL:ONLY"
        return "STANDBY"

    def _render_frame(self, mode: str, frame: int) -> list[RGB]:
        n = max(1, self.config.count)

        if mode == "ALERT:RINGING":
            # Fast amber/red strobe for incoming/missed calls.
            on = (frame // 2) % 2 == 0
            color: RGB = (255, 140, 0) if on else (180, 0, 0)
            return [color] * n

        if mode == "ALERT:COFFEE":
            # Warm pulsing orange alert while coffee coaster sensor is active.
            pulse = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(frame * 0.25))
            c: RGB = (int(255 * pulse), int(95 * pulse), 0)
            return [c] * n

        if mode == "IN:MEETING":
            # Steady soft violet while actively in a meeting (non-distracting on camera).
            return [(72, 0, 120)] * n

        if mode == "REMINDER":
            # Soft sky-white breath for desk timer reminders.
            breath = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(frame * 0.10))
            return [(int(70 * breath), int(110 * breath), int(140 * breath))] * n

        if mode == "COCHLEAR:ON":
            # Subtle cyan-teal indicator on pixel 0 so alerts remain distinct.
            colors = [(0, 0, 0)] * n
            colors[0] = (0, 24, 32)
            return colors

        if mode == "CONNECTED":
            # Calm green breath when XIAO USB + BLE are both up.
            breath = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(frame * 0.08))
            return [(0, int(100 * breath), 0)] * n

        if mode == "SERIAL:ONLY":
            # Dim amber heartbeat while USB is alive but BLE is disconnected.
            breath = 0.2 + 0.8 * (0.5 + 0.5 * math.sin(frame * 0.12))
            return [(int(100 * breath), int(55 * breath), 0)] * n

        return [(0, 0, 0)] * n

    def _push_frame(self, colors: list[RGB]) -> None:
        if self._strip is None:
            return
        try:
            self._strip.set_frame(colors)
        except Exception as exc:
            self._log(f"[PIXELS ERR] {exc}; falling back to dry-run")
            self._strip = None
            self.backend = f"dry-run({type(exc).__name__})"

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            mode = self._select_mode()
            if mode != self._last_mode:
                self._frame = 0
                self._last_mode = mode
                if mode != self._last_logged_mode:
                    self._last_logged_mode = mode
                    self._log(f"[PIXELS] Mode -> {mode}")

            colors = self._render_frame(mode, self._frame)
            self._push_frame(colors)
            self._frame += 1

            self._dirty_event.clear()
            sleep_for = (
                0.35
                if mode in ("STANDBY", "COCHLEAR:ON", "IN:MEETING")
                else self.config.frame_interval
            )

            try:
                await asyncio.wait_for(self._dirty_event.wait(), timeout=sleep_for)
            except asyncio.TimeoutError:
                continue
