from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from tempobeat.classifier import features

SR = 48_000


def _sample_hit(sr: int = SR, seed: int = 0) -> np.ndarray:
    """Deterministic float64 hit-like signal in roughly [-0.5, 0.5]."""
    rng = np.random.default_rng(seed)
    n = features.segment_length(sr)
    env = np.exp(-np.arange(n) / (0.025 * sr))
    return rng.standard_normal(n) * env * 0.2


# --- Metadata & geometry ------------------------------------------------------


def test_feature_names_match_feature_dim():
    assert len(features.FEATURE_NAMES) == features.FEATURE_DIM
    assert len(set(features.FEATURE_NAMES)) == features.FEATURE_DIM


def test_segment_length_and_window_start_at_48k():
    assert features.segment_length(48_000) == 4800
    assert features.window_start(1000, 48_000) == 520


# --- extract() ----------------------------------------------------------------


@pytest.mark.parametrize(
    "segment",
    [
        (_sample_hit() * 10_000).astype(np.int16),
        _sample_hit().astype(np.float32),
        _sample_hit().astype(np.float64),
        np.zeros(features.segment_length(SR), dtype=np.int16),
        np.zeros(features.segment_length(SR), dtype=np.float64),
    ],
    ids=["int16", "float32", "float64", "silent-int16", "silent-float64"],
)
def test_extract_returns_finite_float32_vector(segment):
    out = features.extract(segment, SR)
    assert out.dtype == np.float32
    assert out.shape == (features.FEATURE_DIM,)
    assert np.all(np.isfinite(out))


@pytest.mark.parametrize("scale", [0.1, 4.0])
def test_extract_normalize_true_is_scale_invariant(scale):
    seg = _sample_hit()
    base = features.extract(seg, SR, normalize=True)
    scaled = features.extract(seg * scale, SR, normalize=True)
    assert np.allclose(scaled, base, rtol=1e-4, atol=1e-4)


@pytest.mark.parametrize("scale", [0.1, 4.0])
def test_extract_normalize_false_depends_on_scale(scale):
    seg = _sample_hit()
    base = features.extract(seg, SR, normalize=False)
    scaled = features.extract(seg * scale, SR, normalize=False)
    assert not np.allclose(scaled, base, rtol=1e-4, atol=1e-4)


@pytest.mark.parametrize("normalize", [True, False])
def test_extract_int16_matches_equivalent_float(normalize):
    seg_i16 = np.clip(np.round(_sample_hit() * 20_000), -32768, 32767).astype(np.int16)
    seg_f = seg_i16.astype(np.float64) / 32768.0
    assert np.allclose(
        features.extract(seg_i16, SR, normalize=normalize),
        features.extract(seg_f, SR, normalize=normalize),
        rtol=1e-6,
        atol=1e-6,
    )


def test_extract_zero_pads_shorter_input():
    length = features.segment_length(SR)
    short = _sample_hit()[: length // 2]
    padded = np.pad(short, (0, length - short.size))
    assert np.array_equal(features.extract(short, SR), features.extract(padded, SR))


def test_extract_truncates_longer_input():
    length = features.segment_length(SR)
    rng = np.random.default_rng(1)
    long_seg = rng.standard_normal(length + 1000) * 0.2
    assert np.array_equal(features.extract(long_seg, SR), features.extract(long_seg[:length], SR))


@pytest.mark.parametrize("shape", [(2, 4800), (4800, 2)])
def test_extract_rejects_2d_input(shape):
    with pytest.raises(ValueError):
        features.extract(np.zeros(shape, dtype=np.float32), SR)


def test_spectral_centroid_mean_is_higher_for_higher_frequency_sine():
    t = np.arange(features.segment_length(SR)) / SR
    low = np.sin(2.0 * np.pi * 300.0 * t)
    high = np.sin(2.0 * np.pi * 6000.0 * t)
    idx = features.FEATURE_NAMES.index("centroid_mean")
    assert features.extract(high, SR)[idx] > features.extract(low, SR)[idx]


@pytest.mark.parametrize("sr", [44_100, 48_000])
def test_extract_works_for_44100_and_48000(sr):
    out = features.extract(_sample_hit(sr), sr)
    assert out.dtype == np.float32
    assert out.shape == (features.FEATURE_DIM,)
    assert np.all(np.isfinite(out))


# --- extract_batch() ----------------------------------------------------------


def test_extract_batch_matches_stacked_extract():
    batch = np.stack([_sample_hit(SR, seed=i) for i in range(5)])
    expected = np.stack([features.extract(s, SR) for s in batch])
    got = features.extract_batch(batch, SR)
    assert got.dtype == np.float32
    assert np.array_equal(got, expected)


def test_extract_batch_empty_returns_zero_rows():
    empty = np.zeros((0, features.segment_length(SR)), dtype=np.int16)
    got = features.extract_batch(empty, SR)
    assert got.shape == (0, features.FEATURE_DIM)
    assert got.dtype == np.float32


# --- Pi runtime constraint (AGENTS.md rule 4) ---------------------------------


def test_features_module_does_not_import_forbidden_libraries():
    forbidden = {"librosa", "numba", "torch", "tensorflow"}
    source = Path(features.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden)
