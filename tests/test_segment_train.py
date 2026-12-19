from __future__ import annotations

import importlib.util
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from tempobeat.classifier import features

SR = 48_000
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


def _load_tool(name: str):
    module_name = f"_tempobeat_tool_{name}"
    if module_name in sys.modules:
        return sys.modules[module_name]
    path = TOOLS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


segment = _load_tool("segment")
train = _load_tool("train")


def _synthetic_recording(
    hit_times_s: list[float],
    duration_s: float = 5.0,
    sr: int = SR,
    seed: int = 0,
) -> np.ndarray:
    """16-bit mono recording: ~ -70 dBFS noise floor plus decaying noise bursts."""
    rng = np.random.default_rng(seed)
    n_samples = round(duration_s * sr)
    # -70 dBFS RMS in int16 is 32768 * 10**(-70 / 20) ~= 10.4
    audio = rng.normal(0.0, 10.0, size=n_samples)

    burst_len = round(0.060 * sr)
    env = np.exp(-np.arange(burst_len) / (0.015 * sr))
    for t_s in hit_times_s:
        start = round(t_s * sr)
        end = min(start + burst_len, n_samples)
        if end > start:
            audio[start:end] += rng.normal(0.0, 8_000.0, size=end - start) * env[: end - start]
    return np.clip(np.round(audio), -32768, 32767).astype(np.int16)


def _write_wav(path: Path, samples: np.ndarray, sr: int = SR) -> None:
    nchannels = 1 if samples.ndim == 1 else samples.shape[1]
    data = np.ascontiguousarray(samples, dtype="<i2").tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(nchannels)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data)


# --- tools/segment.py: detect_onsets ------------------------------------------


def test_detect_onsets_detects_synthetic_hits_within_5ms():
    hit_times = [0.5, 1.2, 2.0, 3.1]
    audio = _synthetic_recording(hit_times, duration_s=5.0, sr=SR, seed=0)
    onsets = segment.detect_onsets(audio, SR)
    assert len(onsets) == len(hit_times)
    for detected, expected in zip(onsets / SR, hit_times):
        assert abs(detected - expected) <= 0.005


def test_detect_onsets_returns_empty_for_pure_low_noise():
    audio = _synthetic_recording([], duration_s=5.0, sr=SR, seed=1)
    onsets = segment.detect_onsets(audio, SR)
    assert onsets.size == 0


def test_detect_onsets_respects_refractory_period():
    audio = _synthetic_recording([0.50, 0.55], duration_s=2.0, sr=SR, seed=2)
    onsets = segment.detect_onsets(audio, SR)
    assert len(onsets) == 1
    assert abs(onsets[0] / SR - 0.50) <= 0.005


def test_detect_onsets_finds_both_hits_of_a_fast_pair():
    """Charts have notes 150 ms apart; a player 20 ms early must still get both."""
    audio = _synthetic_recording([0.50, 0.63], duration_s=2.0, sr=SR, seed=2)
    onsets = segment.detect_onsets(audio, SR)
    np.testing.assert_allclose(onsets / SR, [0.50, 0.63], atol=0.005)


# --- tools/segment.py: cut_windows --------------------------------------------


def test_cut_windows_drops_out_of_bounds_onsets_and_returns_int16():
    length = features.segment_length(SR)
    rng = np.random.default_rng(3)
    x = rng.integers(-10_000, 10_000, size=10_000, dtype=np.int16)
    # At 48 kHz: pre = 480, post = 4320 -> valid onset range is [480, 5680].
    onsets = np.array([100, 479, 480, 3000, 5680, 5681, 9900], dtype=np.int64)

    segs, kept = segment.cut_windows(x, onsets, SR)
    assert segs.dtype == np.int16
    assert segs.shape == (3, length)
    assert np.array_equal(kept, np.array([480, 3000, 5680], dtype=np.int64))
    for seg, onset in zip(segs, kept):
        start = features.window_start(int(onset), SR)
        assert np.array_equal(seg, x[start : start + length])


def test_cut_windows_returns_empty_int16_when_all_onsets_out_of_bounds():
    length = features.segment_length(SR)
    x = np.zeros(10_000, dtype=np.int16)
    segs, kept = segment.cut_windows(x, np.array([10, 9990], dtype=np.int64), SR)
    assert segs.dtype == np.int16
    assert segs.shape == (0, length)
    assert kept.size == 0


# --- tools/segment.py: read_wav_mono ------------------------------------------


def test_read_wav_mono_reads_16bit_mono(tmp_path):
    samples = np.array([-32768, -1234, 0, 1234, 32767], dtype=np.int16)
    path = tmp_path / "mono.wav"
    _write_wav(path, samples, sr=48_000)

    got, sr = segment.read_wav_mono(path)
    assert sr == 48_000
    assert got.dtype == np.int16
    assert np.array_equal(got, samples)


def test_read_wav_mono_takes_first_channel_of_stereo(tmp_path):
    left = np.array([100, -200, 300, -400], dtype=np.int16)
    right = np.array([9999, -9999, 8888, -8888], dtype=np.int16)
    path = tmp_path / "stereo.wav"
    _write_wav(path, np.column_stack([left, right]), sr=44_100)

    got, sr = segment.read_wav_mono(path)
    assert sr == 44_100
    assert got.dtype == np.int16
    assert np.array_equal(got, left)


# --- tools/segment.py: main ---------------------------------------------------


def test_segment_main_writes_npz_files_with_expected_keys_and_labels(tmp_path):
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "segments"
    raw_dir.mkdir()

    _write_wav(
        raw_dir / "p1_clap_01.wav",
        _synthetic_recording([0.5, 1.2, 2.0], duration_s=3.0, sr=SR, seed=10),
        sr=SR,
    )
    _write_wav(
        raw_dir / "p1_reject_speech-01.wav",
        _synthetic_recording([0.6, 1.5], duration_s=2.5, sr=SR, seed=11),
        sr=SR,
    )

    rc = segment.main(["--raw-dir", str(raw_dir), "--out-dir", str(out_dir)])
    assert rc == 0

    expected_keys = {"segments", "onsets", "samplerate", "label", "person", "kind", "stem"}
    cases = [
        ("p1_clap_01", "clap", "p1", "", 3),
        ("p1_reject_speech-01", "reject", "p1", "speech", 2),
    ]
    for stem, label, person, kind, n_hits in cases:
        npz_path = out_dir / f"{stem}.npz"
        assert npz_path.is_file()
        with np.load(npz_path) as d:
            assert set(d.files) == expected_keys
            assert str(d["label"]) == label
            assert str(d["person"]) == person
            assert str(d["kind"]) == kind
            assert str(d["stem"]) == stem
            assert int(d["samplerate"]) == SR
            assert d["segments"].dtype == np.int16
            assert d["segments"].shape == (n_hits, features.segment_length(SR))
            assert d["onsets"].shape == (n_hits,)


# --- tools/train.py: make_splits ----------------------------------------------


def test_make_splits_leave_one_person_out_excludes_team_from_test():
    data = SimpleNamespace(
        person=np.array(["p1", "p1", "p2", "p2", "team", "team"]),
        stem=np.array(
            [
                "p1_clap_01",
                "p1_knock_01",
                "p2_clap_01",
                "p2_knock_01",
                "team_reject_music-01",
                "team_reject_music-01",
            ]
        ),
        y=np.array(["clap", "knock", "clap", "knock", "reject", "reject"]),
    )
    mode, splits = train.make_splits(data)
    assert mode == "leave-one-person-out"
    assert [fold for fold, _ in splits] == ["p1", "p2"]
    team_mask = data.person == "team"
    for fold, test_mask in splits:
        assert np.array_equal(test_mask, data.person == fold)
        assert not np.any(test_mask & team_mask)


def test_make_splits_leave_one_recording_out_for_single_player():
    data = SimpleNamespace(
        person=np.array(["p1", "p1", "p1", "p1"]),
        stem=np.array(["p1_clap_01", "p1_clap_01", "p1_knock_01", "p1_reject_speech-01"]),
        y=np.array(["clap", "clap", "knock", "reject"]),
    )
    mode, splits = train.make_splits(data)
    assert mode == "leave-one-recording-out"
    assert [fold for fold, _ in splits] == ["p1_clap_01", "p1_knock_01", "p1_reject_speech-01"]
    for fold, test_mask in splits:
        assert np.array_equal(test_mask, data.stem == fold)
