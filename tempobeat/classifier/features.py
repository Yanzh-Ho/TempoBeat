"""Hit features, shared by training (laptop) and inference (Pi). Owner: B.

AGENTS.md rule 7: this is the ONLY feature implementation. Training and the
audio process both call extract(); never copy this code elsewhere.
AGENTS.md rule 4: numpy only (no librosa/numba), so it runs on the Pi.

Input is a short window around one onset (DESIGN §4.1: ~100 ms):
PRE_ONSET_S before the onset plus POST_ONSET_S after it. Output is a fixed
length float32 vector:

    MFCC 0..12 mean, MFCC 0..12 std, spectral centroid mean and std

By default the window is peak-normalized first, so the features describe
the *timbre and envelope shape* of a hit, not how loud it was. Knocks are
recorded ~18 dB quieter than claps; without normalization the model learns
"quiet = knock" and fails on soft claps or hard knocks.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

PRE_ONSET_S = 0.010  # keep the attack even if the onset estimate is a little late
POST_ONSET_S = 0.090  # default and maximum; a model may use less (train.py --post-onset-ms)
FRAME_S = 0.020
HOP_S = 0.010
N_MELS = 40
N_MFCC = 13
F_MIN = 50.0
F_MAX = 16_000.0
_EPS = 1e-10

FEATURE_NAMES: tuple[str, ...] = (
    *(f"mfcc{i}_mean" for i in range(N_MFCC)),
    *(f"mfcc{i}_std" for i in range(N_MFCC)),
    "centroid_mean",
    "centroid_std",
)
FEATURE_DIM = len(FEATURE_NAMES)


def segment_length(samplerate: int, post_onset_s: float = POST_ONSET_S) -> int:
    """Number of samples in one feature window."""
    if not FRAME_S - PRE_ONSET_S - 1e-9 <= post_onset_s <= POST_ONSET_S + 1e-9:
        raise ValueError(
            f"post_onset_s must be in [{FRAME_S - PRE_ONSET_S:.3f}, {POST_ONSET_S:.3f}], got {post_onset_s}"
        )
    return round((PRE_ONSET_S + post_onset_s) * samplerate)


def window_start(onset_sample: int, samplerate: int) -> int:
    """First sample of the feature window for an onset at onset_sample."""
    return onset_sample - round(PRE_ONSET_S * samplerate)


def _frame_params(samplerate: int) -> tuple[int, int, int]:
    frame_len = round(FRAME_S * samplerate)
    hop = round(HOP_S * samplerate)
    n_fft = 1 << (frame_len - 1).bit_length()
    return frame_len, hop, n_fft


def _hz_to_mel(hz):
    return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)


def _mel_to_hz(mel):
    return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)


@lru_cache(maxsize=8)
def _mel_filterbank(samplerate: int, n_fft: int) -> np.ndarray:
    """(N_MELS, n_fft // 2 + 1) triangular filters on the HTK mel scale."""
    f_max = min(F_MAX, samplerate / 2)
    edges_hz = _mel_to_hz(np.linspace(_hz_to_mel(F_MIN), _hz_to_mel(f_max), N_MELS + 2))
    bins_hz = np.fft.rfftfreq(n_fft, 1.0 / samplerate)
    fb = np.zeros((N_MELS, bins_hz.size))
    for m in range(N_MELS):
        lo, mid, hi = edges_hz[m], edges_hz[m + 1], edges_hz[m + 2]
        rising = (bins_hz - lo) / (mid - lo)
        falling = (hi - bins_hz) / (hi - mid)
        fb[m] = np.maximum(0.0, np.minimum(rising, falling))
    fb.setflags(write=False)
    return fb


@lru_cache(maxsize=1)
def _dct_matrix() -> np.ndarray:
    """(N_MFCC, N_MELS) orthonormal DCT-II."""
    n = np.arange(N_MELS)
    k = np.arange(N_MFCC)[:, None]
    dct = np.cos(np.pi * k * (2 * n + 1) / (2 * N_MELS)) * np.sqrt(2.0 / N_MELS)
    dct[0] /= np.sqrt(2.0)
    dct.setflags(write=False)
    return dct


@lru_cache(maxsize=8)
def _window(frame_len: int) -> np.ndarray:
    w = np.hanning(frame_len)
    w.setflags(write=False)
    return w


def extract(
    segment: np.ndarray, samplerate: int, normalize: bool = True, post_onset_s: float = POST_ONSET_S
) -> np.ndarray:
    """Feature vector (FEATURE_DIM,) float32 for one hit window.

    segment     mono samples, int16 or float in [-1, 1]. Shorter windows are
                zero-padded and longer ones truncated to segment_length().
    normalize   peak-normalize first (default).
    post_onset_s  how much audio after the onset to use (shorter = lower
                latency, less information).
    Training and inference must use the same settings; the saved model
    records them and HitClassifier passes them back in.
    """
    x = np.asarray(segment)
    if x.ndim != 1:
        raise ValueError(f"segment must be mono (1-D), got shape {x.shape}")
    x = x.astype(np.float64)
    if np.issubdtype(np.asarray(segment).dtype, np.integer):
        x /= 32768.0
    length = segment_length(samplerate, post_onset_s)
    if x.size < length:
        x = np.pad(x, (0, length - x.size))
    else:
        x = x[:length]
    x = x - x.mean()
    if normalize:
        peak = np.max(np.abs(x))
        if peak > 0:
            x = x / peak

    frame_len, hop, n_fft = _frame_params(samplerate)
    n_frames = 1 + (length - frame_len) // hop
    idx = np.arange(frame_len)[None, :] + hop * np.arange(n_frames)[:, None]
    frames = x[idx] * _window(frame_len)
    power = np.abs(np.fft.rfft(frames, n=n_fft)) ** 2  # (n_frames, n_bins)

    mel = power @ _mel_filterbank(samplerate, n_fft).T
    mfcc = np.log(mel + _EPS) @ _dct_matrix().T  # (n_frames, N_MFCC)

    freqs = np.fft.rfftfreq(n_fft, 1.0 / samplerate)
    centroid = (power @ freqs) / (power.sum(axis=1) + _EPS) / (samplerate / 2)

    return np.concatenate(
        [mfcc.mean(axis=0), mfcc.std(axis=0), [centroid.mean(), centroid.std()]]
    ).astype(np.float32)


def extract_batch(
    segments: np.ndarray, samplerate: int, normalize: bool = True, post_onset_s: float = POST_ONSET_S
) -> np.ndarray:
    """(N, FEATURE_DIM) features for N windows of equal length."""
    return np.stack([extract(s, samplerate, normalize, post_onset_s) for s in segments]) if len(segments) else (
        np.zeros((0, FEATURE_DIM), dtype=np.float32)
    )
