"""Live classifier test: microphone -> onset -> features -> model. Owner: B.

    python tools/live.py --device 12
    python tools/live.py --log data/live.csv     # also log every hit (for docs/results)

Prints one line per detected hit, e.g.  `  3.42s  CLAP    0.93  ######...`.
This is a test bench for the classifier, NOT the game's audio process (that
is A's, in tempobeat/audio/, and will call HitClassifier the same way).
It uses the TEMPORARY onset detector (tempobeat/classifier/provisional_onset.py),
the same one tools/segment.py used to cut the training data.

"delay" is from the onset sample to the result, counting only audio that has
already arrived; device input latency comes on top. Most of it is waiting
for the 90 ms of audio after the onset that the features need.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import Counter, deque
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent
for p in (_TOOLS.parent, _TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import record  # noqa: E402  (tools/record.py: Capture, import_sounddevice, parse_device)

from tempobeat.classifier import features  # noqa: E402
from tempobeat.classifier.model import MODEL_PATH, HitClassifier, ModelMismatchError  # noqa: E402
from tempobeat.classifier.provisional_onset import THRESHOLD_DB, ProvisionalOnsetDetector  # noqa: E402
from tempobeat.shared import SoundLabel  # noqa: E402

COLORS = {SoundLabel.CLAP: "\033[96m", SoundLabel.KNOCK: "\033[93m", SoundLabel.REJECT: "\033[90m"}
RESET = "\033[0m"


def format_hit(onset_s: float, label: SoundLabel, conf: float, delay_ms: float, color: bool) -> str:
    bar = "#" * round(conf * 10) + "-" * (10 - round(conf * 10))
    text = f"{onset_s:8.2f}s  {label.value.upper():<7} {conf:4.2f}  {bar}  delay {delay_ms:5.1f} ms"
    return f"{COLORS[label]}{text}{RESET}" if color else text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="接麥克風即時測試分類器（Ctrl+C 結束）")
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    parser.add_argument("--device", help="輸入裝置編號或名稱的一部分")
    parser.add_argument("--channels", type=int, default=1)
    parser.add_argument("--channel", type=int, default=0)
    parser.add_argument("--threshold-db", type=float, default=THRESHOLD_DB, help="高於背景雜訊幾 dB 才算 onset")
    parser.add_argument("--log", type=Path, help="把每一下寫進這個 CSV")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument(
        "--ignore-sklearn-version", action="store_true", help="模型的 scikit-learn 版本不同也照用（只限實驗）"
    )
    args = parser.parse_args(argv)

    try:
        clf = HitClassifier.load(args.model, check_version=not args.ignore_sklearn_version)
    except FileNotFoundError:
        sys.exit(f"找不到模型 {args.model}，先執行 python tools/segment.py 和 python tools/train.py")
    except ModelMismatchError as exc:
        sys.exit(str(exc))
    sr = clf.samplerate
    length = clf.window_length
    detector = ProvisionalOnsetDetector(sr, args.threshold_db)

    sd = record.import_sounddevice()
    capture = record.Capture(sd, record.parse_device(args.device), sr, args.channels, args.channel)
    print(f"裝置：{capture.device_name}，{sr} Hz；模型：{args.model}（{', '.join(l.value for l in clf.labels)}）")
    print("拍手或敲擊看看，Ctrl+C 結束。\n")

    log_file = writer = None
    if args.log:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        log_file = args.log.open("w", newline="", encoding="utf-8")
        writer = csv.writer(log_file)
        writer.writerow(["onset_s", "label", "conf", "classify_ms", "delay_ms"])

    pending: deque[int] = deque()
    counts: Counter[SoundLabel] = Counter()
    classify_ms: list[float] = []
    try:
        with capture:
            while True:
                pending.extend(detector.feed(capture.get()))
                while pending:
                    start = features.window_start(pending[0], sr)
                    if start + length > detector.samples_seen:
                        break  # the window's last 90 ms has not arrived yet
                    onset = pending.popleft()
                    window = detector.samples(start, start + length)
                    if window is None:
                        continue  # too close to the start of the stream
                    t0 = time.perf_counter()
                    label, conf = clf.classify(window)
                    ms = (time.perf_counter() - t0) * 1000
                    delay = (detector.samples_seen - onset) / sr * 1000 + ms
                    counts[label] += 1
                    classify_ms.append(ms)
                    print(format_hit(onset / sr, label, conf, delay, color=not args.no_color), flush=True)
                    if writer:
                        writer.writerow([f"{onset / sr:.4f}", label.value, f"{conf:.4f}", f"{ms:.3f}", f"{delay:.1f}"])
    except KeyboardInterrupt:
        pass
    finally:
        if log_file:
            log_file.close()

    print("\n共 " + "、".join(f"{label.value} {counts[label]}" for label in SoundLabel) + " 下")
    if classify_ms:
        ordered = sorted(classify_ms)
        p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
        print(f"分類耗時：平均 {sum(ordered) / len(ordered):.2f} ms，p95 {p95:.2f} ms")
    if capture.overflows:
        print(f"!!! 輸入溢位 {capture.overflows} 次（CPU 跟不上），在 Pi 上要特別注意")
    return 0


if __name__ == "__main__":
    sys.exit(main())
