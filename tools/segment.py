"""Cut every hit out of the raw recordings (DESIGN §4.2). Owner: B.

    python tools/segment.py                 # data/raw -> data/segments
    python tools/segment.py --export-wav    # also write each window as a .wav to listen to

For every data/raw/{stem}.wav this writes data/segments/{stem}.npz with
    segments    (N, L) int16, the feature windows (features.segment_length)
    onsets      (N,) onset sample positions in the raw file
    samplerate, label, person, kind, stem
Every segment inherits the label of its whole recording.

!!! TEMPORARY ONSET DETECTOR !!!
DESIGN §4.2 says segmentation must use the SAME onset detector as the game,
which A is writing in tempobeat/audio/. Until it exists,
tempobeat/classifier/provisional_onset.py stands in for it (tools/live.py uses
the same one). When A's detector lands, replace the call in
segment_file() and re-run this script; the training data then matches what
the game will feed the classifier.
"""

from __future__ import annotations

import argparse
import sys
import wave
from pathlib import Path

import numpy as np

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tempobeat.classifier import features  # noqa: E402
from tempobeat.classifier.provisional_onset import THRESHOLD_DB, provisional_onsets  # noqa: E402
from tempobeat.classifier.recordings import RAW_DIR, RecordingName, list_recordings  # noqa: E402

SEGMENTS_DIR = Path("data") / "segments"


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    """int16 mono samples and sample rate of a 16-bit wav (first channel if stereo)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: need 16-bit PCM, got {8 * w.getsampwidth()}-bit")
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if w.getnchannels() > 1:
            x = x.reshape(-1, w.getnchannels())[:, 0]
    return x.copy(), sr


def cut_windows(x: np.ndarray, onsets: np.ndarray, samplerate: int) -> tuple[np.ndarray, np.ndarray]:
    """(segments, kept_onsets): feature windows that fit inside the recording."""
    length = features.segment_length(samplerate)
    starts = np.array([features.window_start(int(o), samplerate) for o in onsets], dtype=np.int64)
    keep = (starts >= 0) & (starts + length <= x.size)
    segs = np.stack([x[s : s + length] for s in starts[keep]]) if keep.any() else np.zeros((0, length), np.int16)
    return segs.astype(np.int16), onsets[keep]


def segment_file(
    path: Path, name: RecordingName, out_dir: Path, threshold_db: float, export_wav: bool
) -> tuple[int, float]:
    """Segment one recording. Returns (segment count, recording seconds)."""
    x, sr = read_wav_mono(path)
    onsets = provisional_onsets(x, sr, threshold_db)  # TODO: A's detector (tempobeat/audio)
    segments, onsets = cut_windows(x, onsets, sr)
    out_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_dir / f"{name.stem}.npz",
        segments=segments,
        onsets=onsets,
        samplerate=sr,
        label=name.label.value,
        person=name.person,
        kind=name.kind or "",
        stem=name.stem,
    )
    if export_wav:
        wav_dir = out_dir / "wav" / name.stem
        wav_dir.mkdir(parents=True, exist_ok=True)
        for i, (seg, onset) in enumerate(zip(segments, onsets)):
            with wave.open(str(wav_dir / f"{i:04d}_{onset / sr:07.3f}s.wav"), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(seg.astype("<i2").tobytes())
    return len(segments), x.size / sr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="從原始錄音切出每一下打擊（暫用臨時 onset 偵測器）")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--out-dir", type=Path, default=SEGMENTS_DIR)
    parser.add_argument("--threshold-db", type=float, default=THRESHOLD_DB, help="高於背景雜訊幾 dB 才算 onset")
    parser.add_argument("--export-wav", action="store_true", help="另外把每個片段存成 wav，方便試聽檢查")
    args = parser.parse_args(argv)

    recordings = list_recordings(args.raw_dir)
    if not recordings:
        sys.exit(f"{args.raw_dir} 裡沒有符合命名規則的錄音")
    total = 0
    for path, name in recordings:
        count, duration = segment_file(path, name, args.out_dir, args.threshold_db, args.export_wav)
        rate = count / duration * 60 if duration else 0.0
        print(f"{name.stem:28s} {count:4d} 段  （每分鐘 {rate:5.1f} 下）")
        total += count
    print(f"共 {total} 段 -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
