"""Capture mono audio and map sample positions to the monotonic clock."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from queue import Full, Queue

import numpy as np
import sounddevice as sd


# How far back to look for an on-time callback. It must span several callbacks, but
# stay short: samples lost without an overflow flag skew the times for this long.
CLOCK_WINDOW_S = 2.0


class SampleClock:
    """Estimate when each sample was recorded, in time.monotonic() seconds.

    A block can arrive late, but never before its last sample was recorded. So the
    smallest recent gap between a callback and the end of its block is the most
    accurate one, and every sample is timed with it.

    PortAudio's inputBufferAdcTime is not usable on Windows: 19.7.0, the version
    sounddevice bundles, puts it 20 ms late on WASAPI and never sets it on MME
    (docs/results/2026-12-21_timestamp-bias-laptop.md).
    """

    def __init__(self, samplerate: int) -> None:
        self._rate = samplerate
        # (block end, gap), with gaps increasing, so the smallest is always first
        self._gaps: deque[tuple[float, float]] = deque()

    def reset(self) -> None:
        """Forget earlier callbacks, because samples were lost since then."""
        self._gaps.clear()

    def block_start(self, start_sample: int, frames: int, callback_t: float) -> float:
        """Add the block a callback just delivered; return when its first sample was recorded."""
        end = (start_sample + frames) / self._rate
        gap = callback_t - end
        while self._gaps and self._gaps[-1][1] >= gap:
            self._gaps.pop()
        self._gaps.append((end, gap))
        while self._gaps[0][0] < end - CLOCK_WINDOW_S:
            self._gaps.popleft()
        return start_sample / self._rate + self._gaps[0][1]


@dataclass(frozen=True)
class AudioBlock:
    start_sample: int
    first_sample_t: float
    samples: np.ndarray
    input_overflow: bool


class AudioCapture:
    """Read timestamped mono audio blocks from a bounded callback queue."""

    def __init__(
        self,
        samplerate: int,
        device: int | str | None = None,
        blocksize: int = 480,
    ) -> None:
        self._blocks: Queue[AudioBlock] = Queue(maxsize=32)
        self._next_sample = 0
        self._clock = SampleClock(samplerate)
        self.dropped_blocks = 0
        self._stream = sd.InputStream(
            device=device,
            samplerate=samplerate,
            channels=1,
            dtype="float32",
            blocksize=blocksize,
            callback=self._callback,
        )

    def _callback(self, indata, frames, timing, status) -> None:
        callback_t = time.monotonic()
        start_sample = self._next_sample
        self._next_sample += frames
        if status.input_overflow:
            self._clock.reset()
        first_sample_t = self._clock.block_start(start_sample, frames, callback_t)

        block = AudioBlock(
            start_sample=start_sample,
            first_sample_t=first_sample_t,
            samples=indata[:, 0].copy(),
            input_overflow=bool(status.input_overflow),
        )
        try:
            self._blocks.put_nowait(block)
        except Full:
            self.dropped_blocks += 1

    def read(self, timeout: float = 1.0) -> AudioBlock:
        """Get the next block, raising queue.Empty if the timeout expires."""
        return self._blocks.get(timeout=timeout)

    def __enter__(self) -> AudioCapture:
        self._stream.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self._stream.__exit__(exc_type, exc_value, traceback)
