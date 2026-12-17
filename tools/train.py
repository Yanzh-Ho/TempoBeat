"""Train and evaluate the hit classifier (DESIGN §4.1). Owner: B. Runs on the laptop.

    python tools/segment.py      # first: data/raw -> data/segments
    python tools/train.py        # evaluate RF and SVM, save the chosen model

    # Data recorded with different mics goes in separate folders; train on one:
    python tools/segment.py --raw-dir data/raw_laptop --out-dir data/segments_laptop
    python tools/train.py --segments-dir data/segments_laptop

Evaluation never mixes one recording's hits between train and test (hits in
one take are near-duplicates, so a random split looks far better than the
model is):
  * 2+ players: leave-one-person-out, the DESIGN §4.1 target (>= 95%).
    Recordings by TEAM_PERSON (speaker-only music) always stay in training.
  * 1 player:   leave-one-recording-out, as a first sanity check only.

The final model is trained on everything and saved with the settings the Pi
needs to reproduce the features (data/models/ is not committed).
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tempobeat.classifier import features  # noqa: E402
from tempobeat.classifier.recordings import TEAM_PERSON  # noqa: E402
from tempobeat.shared import SoundLabel  # noqa: E402

SEGMENTS_DIR = Path("data") / "segments"
MODEL_PATH = Path("data") / "models" / "classifier.joblib"
LABELS = [label.value for label in SoundLabel]  # clap, knock, reject


class Dataset:
    def __init__(self, segments_dir: Path, normalize: bool, post_onset_s: float = features.POST_ONSET_S) -> None:
        files = sorted(segments_dir.glob("*.npz"))
        if not files:
            sys.exit(f"{segments_dir} 裡沒有片段，先執行 python tools/segment.py")
        xs, ys, persons, stems, kinds = [], [], [], [], []
        rates = set()
        for f in files:
            with np.load(f) as d:
                n = len(d["segments"])
                if n == 0:
                    continue
                sr = int(d["samplerate"])
                rates.add(sr)
                if d["segments"].shape[1] < features.segment_length(sr, post_onset_s):
                    sys.exit(f"{f.name} 的片段比要求的窗口短，請重新執行 tools/segment.py")
                xs.append(features.extract_batch(d["segments"], sr, normalize, post_onset_s))
                ys += [str(d["label"])] * n
                persons += [str(d["person"])] * n
                stems += [str(d["stem"])] * n
                kinds += [str(d["kind"])] * n
        if not xs:
            sys.exit(f"{segments_dir} 的片段檔裡一段都沒有，檢查錄音或調低 segment.py --threshold-db")
        if len(rates) != 1:
            sys.exit(f"錄音的取樣率不一致：{sorted(rates)}，請統一後再訓練")
        self.samplerate = rates.pop()
        self.X = np.concatenate(xs)
        self.y = np.array(ys)
        self.person = np.array(persons)
        self.stem = np.array(stems)
        self.kind = np.array(kinds)


def make_splits(data: Dataset) -> tuple[str, list[tuple[str, np.ndarray]]]:
    """(mode, [(fold name, test mask)]). Training is everything else."""
    players = sorted(set(data.person) - {TEAM_PERSON})
    if len(players) >= 2:
        return "leave-one-person-out", [(p, data.person == p) for p in players]
    stems = sorted({s for s, p in zip(data.stem, data.person) if p != TEAM_PERSON})
    return "leave-one-recording-out", [(s, data.stem == s) for s in stems]


def build_models(seed: int) -> dict:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC

    return {
        "rf": RandomForestClassifier(
            n_estimators=200, min_samples_leaf=2, class_weight="balanced", n_jobs=-1, random_state=seed
        ),
        "svm": make_pipeline(
            StandardScaler(), SVC(C=10.0, gamma="scale", class_weight="balanced", probability=True, random_state=seed)
        ),
    }


def cross_validate(model, data: Dataset, splits) -> tuple[np.ndarray, np.ndarray]:
    """Out-of-fold predictions. Returns (predictions, evaluated mask)."""
    from sklearn.base import clone

    pred = np.full(data.y.shape, "", dtype=object)
    evaluated = np.zeros(data.y.shape, dtype=bool)
    for fold, test in splits:
        train = ~test
        missing = set(data.y[test]) - set(data.y[train])
        if missing:
            print(f"  （跳過 {fold}：訓練集裡沒有 {', '.join(sorted(missing))}，這一類需要更多段錄音）")
            continue
        m = clone(model).fit(data.X[train], data.y[train])
        pred[test] = m.predict(data.X[test])
        evaluated |= test
    return pred, evaluated


def report(name: str, data: Dataset, pred: np.ndarray, evaluated: np.ndarray) -> float:
    from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix

    y, p = data.y[evaluated], pred[evaluated].astype(str)
    labels = [label for label in LABELS if label in set(y) | set(p)]
    bal = balanced_accuracy_score(y, p)
    print(f"\n== {name} ==  accuracy {accuracy_score(y, p):.1%}   balanced accuracy {bal:.1%}   （{len(y)} 段）")
    cm = confusion_matrix(y, p, labels=labels)
    print("  真實 \\ 預測  " + "".join(f"{label:>8}" for label in labels) + "   recall")
    for label, row in zip(labels, cm):
        recall = row[labels.index(label)] / row.sum() if row.sum() else float("nan")
        print(f"  {label:<12}" + "".join(f"{v:>8}" for v in row) + f"   {recall:6.1%}")

    print("  各段錄音：")
    for stem in sorted(set(data.stem[evaluated])):
        mask = data.stem[evaluated] == stem
        truth = y[mask][0]
        counts = Counter(p[mask])
        wrong = ", ".join(f"{k}×{v}" for k, v in counts.most_common() if k != truth)
        print(f"    {stem:28s} {counts[truth] / mask.sum():6.1%}  （{mask.sum()} 段{'；誤判 ' + wrong if wrong else ''}）")
    return bal


def time_inference(model, data: Dataset, normalize: bool, post_onset_s: float, n: int = 200) -> tuple[float, float]:
    """Mean ms per hit for feature extraction and predict_proba, one hit at a time."""
    length = features.segment_length(data.samplerate, post_onset_s)
    rng = np.random.default_rng(0)
    seg = (rng.standard_normal((n, length)) * 3000).astype(np.int16)
    t0 = time.perf_counter()
    feats = [features.extract(s, data.samplerate, normalize, post_onset_s) for s in seg]
    t1 = time.perf_counter()
    for f in feats:
        model.predict_proba(f[None, :])
    t2 = time.perf_counter()
    return (t1 - t0) / n * 1000, (t2 - t1) / n * 1000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="訓練並評估打擊分類器")
    parser.add_argument("--segments-dir", type=Path, default=SEGMENTS_DIR, help=f"要訓練的片段資料夾（預設 {SEGMENTS_DIR}）")
    parser.add_argument("--model", choices=["rf", "svm", "best"], default="best", help="要存的模型（預設：評估最好的）")
    parser.add_argument("--model-out", type=Path, default=MODEL_PATH)
    parser.add_argument("--no-normalize", action="store_true", help="不做音量正規化（只用來比較）")
    parser.add_argument(
        "--post-onset-ms", type=float, default=features.POST_ONSET_S * 1000,
        help=f"onset 後取多少 ms 算特徵（預設 {features.POST_ONSET_S * 1000:g}，也是上限）；越短延遲越低",
    )
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    normalize = not args.no_normalize
    post_onset_s = args.post_onset_ms / 1000
    try:
        features.segment_length(48_000, post_onset_s)
    except ValueError as exc:
        sys.exit(str(exc))

    import warnings

    import joblib
    import sklearn

    # SVC(probability=True) is deprecated from scikit-learn 1.9. The version the
    # Pi can run (Python 3.11?) is not pinned yet; revisit once A pins it.
    warnings.filterwarnings("ignore", message=".*probability.*", category=FutureWarning)

    data = Dataset(args.segments_dir, normalize, post_onset_s)
    mode, splits = make_splits(data)
    counts = Counter(data.y)
    print(f"片段：{len(data.y)}（" + "、".join(f"{k} {counts[k]}" for k in LABELS if counts[k]) + "）")
    reject_kinds = Counter(k for k, y in zip(data.kind, data.y) if y == SoundLabel.REJECT.value)
    if reject_kinds:
        print("  reject：" + "、".join(f"{k} {v}" for k, v in sorted(reject_kinds.items())))
    print(f"錄音者：{', '.join(sorted(set(data.person)))}   評估方式：{mode}   音量正規化：{normalize}   窗口：onset 後 {post_onset_s * 1000:g} ms")
    if mode != "leave-one-person-out":
        print("  注意：只有一位錄音者，結果只能確認流程可行，不代表對新玩家（助教）的準確率。")

    models = build_models(args.seed)
    scores = {}
    for name, model in models.items():
        pred, evaluated = cross_validate(model, data, splits)
        if evaluated.any():
            scores[name] = report(name, data, pred, evaluated)

    choice = max(scores, key=scores.get) if args.model == "best" and scores else args.model
    if choice == "best":
        choice = "rf"
    final = models[choice].fit(data.X, data.y)
    feat_ms, pred_ms = time_inference(final, data, normalize, post_onset_s)
    print(f"\n存檔模型：{choice}（以全部資料重新訓練）")
    print(f"筆電上單一打擊的耗時：特徵 {feat_ms:.2f} ms + 推論 {pred_ms:.2f} ms（Pi 3B 預估慢 5–10 倍，需實測）")

    args.model_out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model": final,
            "labels": list(final.classes_),
            "samplerate": data.samplerate,
            "normalize": normalize,
            "post_onset_s": post_onset_s,
            "feature_names": list(features.FEATURE_NAMES),
            "sklearn_version": sklearn.__version__,
            "evaluation": {"mode": mode, "balanced_accuracy": scores},
            "trained_on": sorted(set(data.stem)),
        },
        args.model_out,
    )
    print(f"-> {args.model_out}（scikit-learn {sklearn.__version__}；Pi 上必須是同一版本）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
