"""Load the trained classifier and classify one hit. Owner: B. Runs on the Pi.

The audio process (A) does, for each onset:

    clf = HitClassifier.load(path)                  # once, at start-up
    window = audio[window_start(onset) : ... + clf.window_length]
    label, conf = clf.classify(window)              # -> HitEvent(t, label, conf)

The model file is written by tools/train.py and carries the settings the
features were trained with (sample rate, normalization); classify() always
uses those, so training and inference cannot drift apart.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from tempobeat.classifier import features
from tempobeat.shared import SoundLabel

MODEL_PATH = Path("data") / "models" / "classifier.joblib"


class ModelMismatchError(RuntimeError):
    """The saved model cannot be used safely in this environment."""


class HitClassifier:
    def __init__(self, bundle: dict) -> None:
        self.model = bundle["model"]
        self.labels = [SoundLabel(label) for label in bundle["labels"]]
        self.samplerate = int(bundle["samplerate"])
        self.normalize = bool(bundle["normalize"])
        # models saved before the window became configurable used the default
        self.post_onset_s = float(bundle.get("post_onset_s", features.POST_ONSET_S))
        if list(bundle["feature_names"]) != list(features.FEATURE_NAMES):
            raise ModelMismatchError("模型的特徵和目前的 features.py 不一致，請重新執行 tools/train.py")

    @classmethod
    def load(cls, path: Path = MODEL_PATH, check_version: bool = True) -> HitClassifier:
        """Load a model saved by tools/train.py.

        check_version: refuse a model saved with a different scikit-learn
        version (AGENTS.md: it may fail to load or silently predict
        differently). Only turn this off for a quick experiment.
        """
        import joblib
        import sklearn

        bundle = joblib.load(path)
        saved = bundle.get("sklearn_version")
        if check_version and saved != sklearn.__version__:
            raise ModelMismatchError(
                f"模型用 scikit-learn {saved} 訓練，這台是 {sklearn.__version__}；"
                "兩邊必須同一版本（見 requirements.txt），請用相同版本重新訓練"
            )
        return cls(bundle)

    @property
    def window_length(self) -> int:
        """Samples the audio process must pass to classify()."""
        return features.segment_length(self.samplerate, self.post_onset_s)

    def classify(self, window: np.ndarray) -> tuple[SoundLabel, float]:
        """(label, confidence in [0, 1]) for one feature window at self.samplerate."""
        feats = features.extract(window, self.samplerate, self.normalize, self.post_onset_s)
        proba = self.model.predict_proba(feats[None, :])[0]
        best = int(np.argmax(proba))
        label = SoundLabel(str(self.model.classes_[best]))
        return label, float(np.clip(proba[best], 0.0, 1.0))
