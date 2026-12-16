"""Capture mono audio and map PortAudio timestamps to the monotonic clock."""

from __future__ import annotations

import time
from dataclasses import dataclass
from queue import Full, Queue

import numpy as np
import sounddevice as sd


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
        first_sample_t = callback_t + (
            timing.inputBufferAdcTime - timing.currentTime
        )
        start_sample = self._next_sample
        self._next_sample += frames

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
