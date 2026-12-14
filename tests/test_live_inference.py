import numpy as np
import pytest

from tempobeat.classifier import features
from tempobeat.classifier.provisional_onset import ProvisionalOnsetDetector, provisional_onsets
from tempobeat.shared import SoundLabel

SR = 48_000
HIT_TIMES = (0.5, 1.2, 2.0, 3.1)


def _hits_audio(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(4 * SR) * 10  # ~ -70 dBFS noise floor
    decay = np.exp(-np.arange(int(0.05 * SR)) / (0.01 * SR))
    for t in HIT_TIMES:
        start = int(t * SR)
        x[start : start + decay.size] += rng.standard_normal(decay.size) * 8000 * decay
    return np.clip(x, -32768, 32767).astype(np.int16)


# --- streaming onset detector ----------------------------------------------


@pytest.mark.parametrize("chunk", [1, 7, 480, 1024, 4 * SR])
def test_streaming_detector_gives_same_onsets_for_any_block_size(chunk):
    x = _hits_audio()
    detector = ProvisionalOnsetDetector(SR)
    found = []
    for i in range(0, x.size, chunk):
        found += detector.feed(x[i : i + chunk])
    found += detector.flush()
    assert found == list(provisional_onsets(x, SR))
    assert len(found) == len(HIT_TIMES)


def test_streaming_detector_keeps_only_recent_history():
    detector = ProvisionalOnsetDetector(SR, history_samples=SR)
    detector.feed(np.zeros(3 * SR, dtype=np.int16))
    assert detector.samples_seen == 3 * SR
    assert detector.samples(0, 100) is None
    assert detector.samples(3 * SR - 100, 3 * SR).shape == (100,)
    assert detector.samples(3 * SR - 100, 3 * SR + 1) is None


def test_onset_is_reported_once_enough_attack_audio_has_arrived():
    x = _hits_audio()
    detector = ProvisionalOnsetDetector(SR)
    first = int(HIT_TIMES[0] * SR)
    assert detector.feed(x[: first + 10]) == []
    reported = detector.feed(x[first + 10 : first + int(0.04 * SR)])
    assert len(reported) == 1
    assert abs(reported[0] - first) <= 0.005 * SR


# --- HitClassifier ----------------------------------------------------------


def _bundle(sklearn_version=None):
    sklearn = pytest.importorskip("sklearn")
    from sklearn.dummy import DummyClassifier

    X = np.zeros((3, features.FEATURE_DIM))
    model = DummyClassifier(strategy="prior").fit(X, ["clap", "clap", "knock"])
    return {
        "model": model,
        "labels": list(model.classes_),
        "samplerate": SR,
        "normalize": True,
        "feature_names": list(features.FEATURE_NAMES),
        "sklearn_version": sklearn_version or sklearn.__version__,
    }


def test_hit_classifier_returns_label_and_confidence(tmp_path):
    joblib = pytest.importorskip("joblib")
    from tempobeat.classifier.model import HitClassifier

    path = tmp_path / "m.joblib"
    joblib.dump(_bundle(), path)
    clf = HitClassifier.load(path)
    assert clf.window_length == features.segment_length(SR)
    label, conf = clf.classify(np.zeros(clf.window_length, dtype=np.int16))
    assert label is SoundLabel.CLAP
    assert conf == pytest.approx(2 / 3)


def test_hit_classifier_refuses_other_sklearn_version(tmp_path):
    joblib = pytest.importorskip("joblib")
    from tempobeat.classifier.model import HitClassifier, ModelMismatchError

    path = tmp_path / "m.joblib"
    joblib.dump(_bundle(sklearn_version="0.0.1"), path)
    with pytest.raises(ModelMismatchError):
        HitClassifier.load(path)
    HitClassifier.load(path, check_version=False)  # explicit opt-out still works


def test_hit_classifier_refuses_stale_feature_set():
    from tempobeat.classifier.model import HitClassifier, ModelMismatchError

    bundle = _bundle()
    bundle["feature_names"] = ["old"]
    with pytest.raises(ModelMismatchError):
        HitClassifier(bundle)


# --- configurable feature window -------------------------------------------


def test_shorter_window_uses_only_the_start_of_the_segment():
    rng = np.random.default_rng(1)
    full = (rng.standard_normal(features.segment_length(SR)) * 3000).astype(np.int16)
    short_len = features.segment_length(SR, 0.06)
    assert short_len == round(0.07 * SR)
    np.testing.assert_array_equal(
        features.extract(full, SR, post_onset_s=0.06),
        features.extract(full[:short_len], SR, post_onset_s=0.06),
    )


@pytest.mark.parametrize("post", [0.005, 0.2])
def test_window_outside_supported_range_is_rejected(post):
    with pytest.raises(ValueError):
        features.segment_length(SR, post)


def test_hit_classifier_uses_the_window_saved_with_the_model():
    from tempobeat.classifier.model import HitClassifier

    bundle = _bundle()
    bundle["post_onset_s"] = 0.06
    assert HitClassifier(bundle).window_length == features.segment_length(SR, 0.06)
    del bundle["post_onset_s"]  # older model files
    assert HitClassifier(bundle).window_length == features.segment_length(SR)
