"""Streaming onset detector: the game's detector (DESIGN §3.2). Owner: A.

Written by B as a stand-in, adopted as the official detector (agreed by A).
DESIGN §4.2: training data must be segmented with the SAME onset detector the
game uses, so the game's audio process, tools/segment.py (offline) and
tools/live.py (live mic) all use this module. Changing any parameter below
changes which hits the classifier sees: re-run tools/segment.py and
tools/train.py afterwards.

Energy-based and causal: a hop is an onset when its energy is THRESHOLD_DB
above the running noise floor and RISE_DB above the last few hops. The onset
is then refined to the first sample reaching ONSET_FRACTION of the hit's
peak, which needs ATTACK_S of audio after the hop, so onsets are reported
about 25 ms after they happen.
"""

from __future__ import annotations

from collections import deque

import numpy as np

HOP_S = 0.005
THRESHOLD_DB = 20.0  # above the running noise floor
RISE_DB = 10.0  # jump over the last few hops
RISE_LOOKBACK = 4  # hops (20 ms)
REFRACTORY_S = 0.12  # charts have notes 150 ms apart; leave room for timing jitter
FLOOR_WINDOW_S = 2.0
FLOOR_PERCENTILE = 20
ONSET_FRACTION = 0.2
ATTACK_S = 0.02
HISTORY_S = 2.0  # audio kept for refining onsets and cutting feature windows


class OnsetDetector:
    """Feed audio in blocks of any size; get onset sample positions back.

    Sample positions count from the first sample ever fed. Recent audio
    (HISTORY_S) stays available through samples() for cutting windows.
    """

    def __init__(
        self, samplerate: int, threshold_db: float = THRESHOLD_DB, history_samples: int | None = None
    ) -> None:
        self.samplerate = samplerate
        self.threshold_db = threshold_db
        self.hop = max(1, round(HOP_S * samplerate))
        self._attack = round(ATTACK_S * samplerate)
        self._refractory = round(REFRACTORY_S / HOP_S)
        self._floor_db: deque[float] = deque(maxlen=max(1, round(FLOOR_WINDOW_S / HOP_S)))
        self._rise_db: deque[float] = deque(maxlen=RISE_LOOKBACK)
        if history_samples is None:
            history_samples = round(HISTORY_S * samplerate)
        self._history = max(history_samples, 4 * self.hop + self._attack)
        self._buf = np.zeros(0, dtype=np.float64)
        self._buf_start = 0  # absolute index of _buf[0]
        self._hops_done = 0
        self._last_onset_hop = -self._refractory
        self._candidates: list[int] = []  # hop indices waiting for attack audio

    @property
    def samples_seen(self) -> int:
        return self._buf_start + self._buf.size

    def samples(self, start: int, end: int) -> np.ndarray | None:
        """Float samples [start, end) if still in the history, else None."""
        if start < self._buf_start or end > self.samples_seen or start > end:
            return None
        return self._buf[start - self._buf_start : end - self._buf_start]

    def feed(self, block: np.ndarray) -> list[int]:
        """Add mono audio (int16, or float in [-1, 1]); return newly found onsets."""
        x = np.asarray(block).reshape(-1)
        x = x.astype(np.float64) / 32768.0 if np.issubdtype(x.dtype, np.integer) else x.astype(np.float64)
        self._buf = np.concatenate([self._buf, x])

        while (self._hops_done + 1) * self.hop <= self.samples_seen:
            self._process_hop(self._hops_done)
            self._hops_done += 1

        onsets = self._refine_ready(final=False)
        self._trim()
        return onsets

    def flush(self) -> list[int]:
        """End of stream: refine pending candidates with whatever audio is left."""
        return self._refine_ready(final=True)

    def _process_hop(self, i: int) -> None:
        seg = self.samples(i * self.hop, (i + 1) * self.hop)
        db = 10.0 * np.log10(np.mean(seg * seg) + 1e-12)
        if (
            len(self._rise_db) == RISE_LOOKBACK
            and i - self._last_onset_hop >= self._refractory
            and db >= np.percentile(self._floor_db, FLOOR_PERCENTILE) + self.threshold_db
            and db - min(self._rise_db) >= RISE_DB
        ):
            self._candidates.append(i)
            self._last_onset_hop = i
        self._floor_db.append(db)
        self._rise_db.append(db)

    def _refine_ready(self, final: bool) -> list[int]:
        onsets = []
        while self._candidates:
            i = self._candidates[0]
            lo = (i - 1) * self.hop
            hi = i * self.hop + self._attack
            if hi > self.samples_seen and not final:
                break
            self._candidates.pop(0)
            region = np.abs(self.samples(max(lo, self._buf_start), min(hi, self.samples_seen)))
            if region.size == 0 or region.max() == 0:
                continue
            above = np.flatnonzero(region >= ONSET_FRACTION * region.max())
            onsets.append(max(lo, self._buf_start) + int(above[0]))
        return onsets

    def _trim(self) -> None:
        excess = self._buf.size - self._history
        if excess > 0:
            self._buf = self._buf[excess:]
            self._buf_start += excess


def detect_onsets(x: np.ndarray, samplerate: int, threshold_db: float = THRESHOLD_DB) -> np.ndarray:
    """Onsets of a whole recording (offline use of the same streaming detector)."""
    detector = OnsetDetector(samplerate, threshold_db, history_samples=np.asarray(x).size)
    onsets = detector.feed(x) + detector.flush()
    return np.asarray(onsets, dtype=np.int64)
