"""Local USB microphone spike monitor for VanGogh Box (log-only first pass).

Reads raw 16-bit mono PCM straight from `arecord` in memory (zero network or
cloud audio traffic), tracks a rolling median noise floor, and emits log events
when a sudden sound spike rises above the configured threshold.
"""

import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
import math
import statistics
import struct
import time

OnSoundLog = Callable[[str], None]


@dataclass(frozen=True)
class SoundConfig:
    """Configuration for local ALSA USB microphone spike monitoring."""

    device: str = "plughw:CARD=B100,DEV=0"
    sample_rate: int = 16000
    chunk_sec: float = 0.2
    spike_db: float = 15.0
    min_dbfs: float = -22.0
    cooldown_sec: float = 3.0
    baseline_window: int = 25
    reconnect_delay: float = 10.0
    dry_run: bool = False


def compute_dbfs(pcm_bytes: bytes) -> float:
    """Compute RMS loudness in dBFS for 16-bit little-endian mono PCM bytes."""
    count = len(pcm_bytes) // 2
    if count == 0:
        return -90.0
    samples = struct.unpack(f"<{count}h", pcm_bytes[: count * 2])
    mean_sq = sum(s * s for s in samples) / count
    if mean_sq <= 0:
        return -90.0
    rms = math.sqrt(mean_sq)
    return 20.0 * math.log10(rms / 32768.0)


class SoundMonitor:
    """Background asyncio listener that logs ambient sound spikes via `arecord`."""

    def __init__(
        self,
        config: SoundConfig | None = None,
        on_log: OnSoundLog | None = None,
    ) -> None:
        self.config = config or SoundConfig()
        self.on_log = on_log
        self._task: asyncio.Task[None] | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._stop_event = asyncio.Event()
        self._history: deque[float] = deque(maxlen=max(5, self.config.baseline_window))
        self._last_spike_mono: float = -1e9
        self.status: str = "disabled"

    def start(self) -> str:
        """Start the background `arecord` monitoring task, or stay disabled in dry-run."""
        if self.config.dry_run:
            self.status = "disabled(env)"
            self._log(f"Disabled by env (device={self.config.device})")
            return self.status
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._history.clear()
            self._task = asyncio.create_task(self._run_loop(), name="sound-monitor")
            self.status = f"log-only({self.config.device})"
        return self.status

    async def stop(self) -> None:
        """Stop the background task and terminate any active `arecord` subprocess."""
        self._stop_event.set()
        if self._proc is not None and self._proc.returncode is None:
            try:
                self._proc.terminate()
            except ProcessLookupError:
                pass
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._proc = None
        self.status = "stopped"

    def process_dbfs(self, db: float, now_mono: float | None = None) -> tuple[bool, float, float]:
        """Update the rolling median noise floor and return (is_spike, floor_db, delta_db)."""
        now = time.monotonic() if now_mono is None else now_mono
        if len(self._history) < 5:
            self._history.append(db)
            return False, db, 0.0

        floor_db = statistics.median(self._history)
        delta_db = db - floor_db
        is_spike = (
            db >= self.config.min_dbfs
            and delta_db >= self.config.spike_db
            and (now - self._last_spike_mono) >= self.config.cooldown_sec
        )
        # Always append so sustained loud noise eventually becomes the new floor,
        # while a brief spike barely moves the rolling median.
        self._history.append(db)
        if is_spike:
            self._last_spike_mono = now
            self._log(
                f"Spike {db:.1f} dBFS (+{delta_db:.1f} dB over {floor_db:.1f} floor)"
            )
        return is_spike, floor_db, delta_db

    async def _run_loop(self) -> None:
        chunk_samples = max(160, int(self.config.sample_rate * self.config.chunk_sec))
        chunk_bytes = chunk_samples * 2
        cmd = [
            "arecord",
            "-q",
            "-D",
            self.config.device,
            "-f",
            "S16_LE",
            "-r",
            str(self.config.sample_rate),
            "-c",
            "1",
            "-t",
            "raw",
        ]

        while not self._stop_event.is_set():
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                self._proc = proc
                self._log(
                    f"Listening (log-only) on {self.config.device} "
                    f"(+{self.config.spike_db:.0f} dB / >= {self.config.min_dbfs:.0f} dBFS)"
                )
                assert proc.stdout is not None
                while not self._stop_event.is_set():
                    try:
                        data = await proc.stdout.readexactly(chunk_bytes)
                    except asyncio.IncompleteReadError:
                        break
                    self.process_dbfs(compute_dbfs(data))

                if self._stop_event.is_set():
                    break
                err_text = ""
                if proc.stderr is not None:
                    raw_err = await proc.stderr.read()
                    err_text = raw_err.decode("utf-8", errors="replace").strip()
                rc = await proc.wait()
                detail = f": {err_text}" if err_text else ""
                self._log(
                    f"arecord exited (rc={rc}){detail}; retry in {self.config.reconnect_delay:.0f}s"
                )
            except FileNotFoundError:
                self._log("arecord not found; install alsa-utils")
                self.status = "missing(arecord)"
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log(f"Monitor error: {exc}; retry in {self.config.reconnect_delay:.0f}s")
            finally:
                if self._proc is not None and self._proc.returncode is None:
                    try:
                        self._proc.terminate()
                        await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                    except Exception:
                        pass
                self._proc = None

            if self._stop_event.is_set():
                break
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.config.reconnect_delay,
                )
            except asyncio.TimeoutError:
                continue

    def _log(self, message: str) -> None:
        if self.on_log is None:
            return
        try:
            self.on_log(message)
        except Exception:
            pass
