"""Record raw training data for the hit classifier (DESIGN §4.2). Owner: B.

Run on the Pi with the Seiren, placed exactly as for the demo (tape marks).
Every take is one kind of sound only; its label comes from the file name,
see tempobeat/classifier/recordings.py.

    python tools/record.py devices                          # find the mic
    python tools/record.py check                            # live level, Ctrl+C to stop
    python tools/record.py record --person p1 --label clap --takes 2
    python tools/record.py record --person p1 --label reject --kind speech
    python tools/record.py status                           # who has recorded what

Output: data/raw/{person}_{label}_{session}.wav (16-bit mono) and a sidecar
{stem}.json with device, sample rate, peak level and clipping counts.
A take is written to {stem}.wav.part and only renamed when it completes, so
an interrupted take never looks like a finished one.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import sys
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

# Allow `python tools/record.py` from the repo root without installing.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tempobeat.classifier.recordings import (  # noqa: E402
    RAW_DIR,
    REJECT_KINDS,
    RecordingName,
    list_recordings,
    next_recording_name,
)
from tempobeat.shared import SoundLabel  # noqa: E402

SIDECAR_SCHEMA_VERSION = 1
DEFAULT_SAMPLERATE = 48_000  # DESIGN §10: prefer 48k; A confirms what the Seiren supports
DEFAULT_DURATION = 60.0  # DESIGN §4.2: one-minute takes
INT16_FULL_SCALE = 32768.0
SILENCE_DBFS = -60.0  # quieter than this for the first seconds: probably muted
SILENCE_CHECK_S = 2.0
METER_INTERVAL_S = 0.1
METER_WIDTH = 30
METER_FLOOR_DBFS = -60.0

TIPS: dict[str, str] = {
    "clap": "拍手：在麥克風正前方的膠帶標記處拍，力道輕重交替，每下間隔至少 0.5 秒。",
    "knock": "敲擊：用指節敲敲擊板（放在膠帶標記處），力道輕重交替，每下間隔至少 0.5 秒。",
    "speech": "說話：在玩家位置正常說話、聊天，音量有大有小。",
    "laugh": "笑聲：在玩家位置笑，可以多人一起。",
    "cough": "咳嗽、清喉嚨，每下間隔至少 0.5 秒。",
    "keyboard": "在麥克風附近打字、敲鍵盤。",
    "mouse": "在麥克風附近點滑鼠、滾滾輪。",
    "bump": "碰桌子、放下杯子或手機、移動椅子，但不要拍手或敲擊板。",
    "music": "用 demo 時的音量和擺位從喇叭播放歌曲，整段不要做任何打擊。",
    "mixed": "混合：同一段裡自由穿插上面幾種干擾聲（說話、笑、咳嗽、碰桌子、鍵盤滑鼠等），可以多人一起，但不要拍手或敲擊板。",
}
GENERAL_TIPS = (
    "不要碰麥克風頂部（tap-to-mute），開始前確認 LED 不是靜音狀態。",
    "這一段只能有一種聲音；錄錯了就按 Ctrl+C 放棄，重錄一段。",
)


# --- levels -----------------------------------------------------------------


def to_dbfs(amplitude: float) -> float:
    """Linear amplitude in [0, 1] -> dBFS; silence is -inf."""
    return 20.0 * math.log10(amplitude) if amplitude > 0 else -math.inf


def block_levels(block: np.ndarray) -> tuple[float, float]:
    """(rms_dbfs, peak_dbfs) of an int16 block."""
    if block.size == 0:
        return -math.inf, -math.inf
    x = block.astype(np.float64) / INT16_FULL_SCALE
    rms = float(np.sqrt(np.mean(x * x)))
    peak = float(np.max(np.abs(x)))
    return to_dbfs(rms), to_dbfs(peak)


def count_clipped(block: np.ndarray) -> int:
    """Samples at the int16 rails, i.e. the input was clipped."""
    return int(np.count_nonzero((block >= 32767) | (block <= -32768)))


def meter_bar(dbfs: float, width: int = METER_WIDTH, floor: float = METER_FLOOR_DBFS) -> str:
    if not math.isfinite(dbfs) or dbfs <= floor:
        filled = 0
    else:
        filled = round(width * min(1.0, (dbfs - floor) / -floor))
    return "#" * filled + "-" * (width - filled)


def format_db(dbfs: float) -> str:
    return "  -inf" if not math.isfinite(dbfs) else f"{dbfs:6.1f}"


# --- take writer --------------------------------------------------------------


@dataclass
class TakeStats:
    frames: int = 0
    peak: int = 0  # max |sample|, int16 units
    clipped_samples: int = 0
    input_overflows: int = 0

    def add(self, block: np.ndarray) -> None:
        if block.size == 0:
            return
        self.frames += block.shape[0]
        self.peak = max(self.peak, int(np.max(np.abs(block.astype(np.int32)))))
        self.clipped_samples += count_clipped(block)

    @property
    def peak_dbfs(self) -> float:
        return to_dbfs(self.peak / INT16_FULL_SCALE)


class TakeWriter:
    """Streams int16 mono audio to {stem}.wav.part, then commits or aborts.

    Writing as we go keeps memory flat on the Pi and means a crash leaves
    only a .part file behind.
    """

    def __init__(self, raw_dir: Path, name: RecordingName, samplerate: int) -> None:
        self.raw_dir = raw_dir
        self.name = name
        self.samplerate = samplerate
        self.final_path = raw_dir / name.filename
        self.part_path = raw_dir / (name.filename + ".part")
        self.sidecar_path = raw_dir / f"{name.stem}.json"
        if self.final_path.exists() or self.sidecar_path.exists():
            raise FileExistsError(f"{self.final_path} already exists; refusing to overwrite")
        raw_dir.mkdir(parents=True, exist_ok=True)
        self.stats = TakeStats()
        self._wav = wave.open(str(self.part_path), "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(samplerate)

    def write(self, block: np.ndarray) -> None:
        block = np.ascontiguousarray(block, dtype="<i2").reshape(-1)
        self._wav.writeframes(block.tobytes())
        self.stats.add(block)

    def commit(self, metadata: dict) -> Path:
        """Close, rename .part to .wav and write the sidecar JSON."""
        self._wav.close()
        if self.final_path.exists():
            raise FileExistsError(f"{self.final_path} appeared while recording; kept {self.part_path}")
        os.replace(self.part_path, self.final_path)
        sidecar = {
            "schema_version": SIDECAR_SCHEMA_VERSION,
            "file": self.final_path.name,
            "person": self.name.person,
            "label": self.name.label.value,
            "kind": self.name.kind,
            "session": self.name.session,
            "samplerate": self.samplerate,
            "frames": self.stats.frames,
            "duration_s": round(self.stats.frames / self.samplerate, 3),
            "peak_dbfs": round(self.stats.peak_dbfs, 2) if self.stats.peak else None,
            "clipped_samples": self.stats.clipped_samples,
            "input_overflows": self.stats.input_overflows,
            **metadata,
        }
        self.sidecar_path.write_text(
            json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return self.final_path

    def abort(self) -> None:
        """Close and delete the .part file."""
        try:
            self._wav.close()
        finally:
            self.part_path.unlink(missing_ok=True)


# --- status -------------------------------------------------------------------


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / w.getframerate()


def summarize(raw_dir: Path) -> dict[tuple[str, str], tuple[int, float]]:
    """{(person, "clap" | "knock" | "reject:kind"): (takes, seconds)}."""
    table: dict[tuple[str, str], tuple[int, float]] = {}
    for path, name in list_recordings(raw_dir):
        column = name.label.value if name.kind is None else f"{name.label.value}:{name.kind}"
        takes, seconds = table.get((name.person, column), (0, 0.0))
        table[(name.person, column)] = (takes + 1, seconds + wav_duration(path))
    return table


def format_status(raw_dir: Path) -> str:
    table = summarize(raw_dir)
    lines = [f"資料夾：{raw_dir}"]
    if not table:
        lines.append("（還沒有錄音）")
    else:
        lines.append(f"{'person':<10}{'label':<18}{'takes':>6}{'minutes':>9}")
        for (person, column), (takes, seconds) in sorted(table.items()):
            lines.append(f"{person:<10}{column:<18}{takes:>6}{seconds / 60:>9.1f}")
    if raw_dir.is_dir():
        named = {path for path, _ in list_recordings(raw_dir)}
        stray = sorted(p.name for p in raw_dir.glob("*.wav") if p not in named)
        partial = sorted(p.name for p in raw_dir.glob("*.wav.part"))
        if stray:
            lines.append("命名不符規則，會被忽略：" + ", ".join(stray))
        if partial:
            lines.append("未完成的錄音（可刪除）：" + ", ".join(partial))
    return "\n".join(lines)


# --- audio I/O ----------------------------------------------------------------


def import_sounddevice():
    try:
        import sounddevice as sd
    except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
        sys.exit(
            f"無法載入 sounddevice（{exc}）。\n"
            "  pip install sounddevice\n"
            "  Pi 上另外需要：sudo apt install libportaudio2"
        )
    return sd


def parse_device(text: str | None):
    """Device index (int) or name substring, as sounddevice accepts."""
    if text is None:
        return None
    return int(text) if text.isdigit() else text


class Capture:
    """sounddevice input stream that hands mono int16 blocks to the main thread."""

    def __init__(self, sd, device, samplerate: int, channels: int, channel: int) -> None:
        if not 0 <= channel < channels:
            raise SystemExit(f"--channel {channel} 超出範圍（共 {channels} 聲道）")
        self.blocks: queue.Queue[np.ndarray] = queue.Queue()
        self.overflows = 0
        self._channel = channel

        def callback(indata, frames, time_info, status):  # runs on the audio thread
            if status.input_overflow:
                self.overflows += 1
            self.blocks.put(indata[:, self._channel].copy())

        try:
            self.stream = sd.InputStream(
                device=device, samplerate=samplerate, channels=channels,
                dtype="int16", callback=callback,
            )
        except sd.PortAudioError as exc:
            raise SystemExit(
                f"無法開啟輸入裝置：{exc}\n"
                "  用 `python tools/record.py devices` 找裝置，或換 --samplerate / --channels。\n"
                "  Pi 上可用 `arecord --dump-hw-params -D hw:1` 確認支援的取樣率。"
            ) from None
        self.device_name = sd.query_devices(self.stream.device)["name"]

    def __enter__(self) -> Capture:
        self.stream.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stream.stop()
        self.stream.close()

    def get(self, timeout: float = 1.0) -> np.ndarray:
        try:
            return self.blocks.get(timeout=timeout)
        except queue.Empty:
            raise SystemExit("麥克風超過 1 秒沒有送資料，裝置可能被拔掉或被別的程式占用。") from None

    def drain(self) -> None:
        while True:
            try:
                self.blocks.get_nowait()
            except queue.Empty:
                return


class Meter:
    """One rewriting status line on stderr, refreshed ~10 times a second."""

    def __init__(self) -> None:
        self._last = 0.0
        self._peak_hold = -math.inf

    def update(self, block: np.ndarray, suffix: str = "", force: bool = False) -> None:
        rms, peak = block_levels(block)
        self._peak_hold = max(self._peak_hold, peak)
        now = time.monotonic()
        if not force and now - self._last < METER_INTERVAL_S:
            return
        self._last = now
        clip = "  CLIP!" if self._peak_hold >= -0.1 else ""
        sys.stderr.write(
            f"\r[{meter_bar(self._peak_hold)}] peak {format_db(self._peak_hold)} dBFS"
            f"  rms {format_db(rms)}{clip}  {suffix}   "
        )
        sys.stderr.flush()
        self._peak_hold = -math.inf

    @staticmethod
    def end_line() -> None:
        sys.stderr.write("\n")
        sys.stderr.flush()


# --- commands -----------------------------------------------------------------


def cmd_devices(args) -> int:
    sd = import_sounddevice()
    print(sd.query_devices())
    print("\n> 是預設輸入、< 是預設輸出。用 --device 指定編號或名稱的一部分（例如 Seiren）。")
    return 0


def cmd_check(args) -> int:
    sd = import_sounddevice()
    capture = Capture(sd, parse_device(args.device), args.samplerate, args.channels, args.channel)
    print(f"裝置：{capture.device_name}，{args.samplerate} Hz。拍幾下看看音量，Ctrl+C 結束。")
    print("建議：最大聲的拍手峰值在 -6 到 -1 dBFS 之間，不要出現 CLIP!。")
    meter = Meter()
    try:
        with capture:
            while True:
                meter.update(capture.get())
    except KeyboardInterrupt:
        pass
    finally:
        Meter.end_line()
    return 0


def countdown(capture: Capture, meter: Meter, seconds: int) -> None:
    """Count down while showing the live level (so a muted mic is obvious)."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        meter.update(capture.get(), suffix=f"{math.ceil(left)} 秒後開始…")
    Meter.end_line()
    capture.drain()  # the countdown audio is not part of the take


def record_one(capture: Capture, args, name: RecordingName) -> Path | None:
    """Record one take. Returns the .wav path, or None if aborted."""
    target_frames = round(args.duration * args.samplerate)
    meter = Meter()
    print(f"\n=== {name.filename}（{args.duration:g} 秒）===")
    try:
        countdown(capture, meter, args.countdown)
    except KeyboardInterrupt:
        Meter.end_line()
        print("已取消這一段。")
        return None
    print(">>> 開始！")
    writer = TakeWriter(args.raw_dir, name, args.samplerate)
    overflows_before = capture.overflows
    warned_silent = False
    started_at = datetime.now().astimezone()
    try:
        while writer.stats.frames < target_frames:
            block = capture.get()[: target_frames - writer.stats.frames]
            writer.write(block)
            left = (target_frames - writer.stats.frames) / args.samplerate
            meter.update(block, suffix=f"剩 {left:4.1f} 秒")
            if (
                not warned_silent
                and writer.stats.frames >= SILENCE_CHECK_S * args.samplerate
                and writer.stats.peak_dbfs < SILENCE_DBFS
            ):
                warned_silent = True
                Meter.end_line()
                print("!!! 幾乎沒有聲音：麥克風可能是靜音（看頂部 LED），或選錯了裝置。")
    except KeyboardInterrupt:
        Meter.end_line()
        writer.stats.input_overflows = capture.overflows - overflows_before
        if args.keep_partial and writer.stats.frames:
            path = writer.commit(_metadata(args, capture, started_at, partial=True))
            print(f"已中斷，保留前 {writer.stats.frames / args.samplerate:.1f} 秒：{path}")
            return path
        writer.abort()
        print("已中斷，這一段不保存。")
        return None
    except BaseException:
        writer.abort()
        raise
    Meter.end_line()
    writer.stats.input_overflows = capture.overflows - overflows_before
    path = writer.commit(_metadata(args, capture, started_at, partial=False))
    _report(writer.stats, path)
    return path


def _metadata(args, capture: Capture, started_at: datetime, partial: bool) -> dict:
    return {
        "recorded_at": started_at.isoformat(timespec="seconds"),
        "device": capture.device_name,
        "channels_captured": args.channels,
        "channel": args.channel,
        "partial": partial,
        "note": args.note,
    }


def _report(stats: TakeStats, path: Path) -> None:
    print(f"已存檔：{path}  峰值 {format_db(stats.peak_dbfs).strip()} dBFS")
    if stats.clipped_samples:
        print(f"!!! 有 {stats.clipped_samples} 個樣本削峰：調低增益或離麥克風遠一點後重錄。")
    if stats.input_overflows:
        print(f"!!! 有 {stats.input_overflows} 次輸入溢位（掉樣本）：關掉其他程式後重錄。")
    if stats.peak_dbfs < SILENCE_DBFS:
        print("!!! 整段幾乎沒有聲音，這一段請刪掉重錄。")


def cmd_record(args) -> int:
    label = SoundLabel(args.label)
    if label is SoundLabel.REJECT and args.kind is None:
        sys.exit("--label reject 需要 --kind，建議值：" + ", ".join(REJECT_KINDS))
    try:  # validate person/kind before touching the audio device
        first = next_recording_name(args.raw_dir, args.person, label, args.kind)
    except ValueError as exc:
        sys.exit(str(exc))

    print(TIPS.get(args.kind or args.label, ""))
    for tip in GENERAL_TIPS:
        print("  - " + tip)

    sd = import_sounddevice()
    capture = Capture(sd, parse_device(args.device), args.samplerate, args.channels, args.channel)
    print(f"裝置：{capture.device_name}，{args.samplerate} Hz")
    saved: list[Path] = []
    with capture:
        for take in range(args.takes):
            if take > 0:
                capture.drain()
                try:
                    answer = input("\n按 Enter 錄下一段，輸入 q 結束：")
                except (KeyboardInterrupt, EOFError):
                    break
                if answer.strip().lower() == "q":
                    break
                capture.drain()  # audio queued while waiting for Enter
            name = first if take == 0 else next_recording_name(args.raw_dir, args.person, label, args.kind)
            path = record_one(capture, args, name)
            if path is not None:
                saved.append(path)
    print(f"\n本次存了 {len(saved)} 段。")
    print(format_status(args.raw_dir))
    return 0


def cmd_status(args) -> int:
    print(format_status(args.raw_dir))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="錄製分類器的訓練資料（DESIGN §4.2）")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_audio_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--device", help="輸入裝置編號或名稱的一部分（預設：系統預設輸入）")
        p.add_argument("--samplerate", type=int, default=DEFAULT_SAMPLERATE)
        p.add_argument("--channels", type=int, default=1, help="擷取的聲道數，裝置不支援單聲道時改 2")
        p.add_argument("--channel", type=int, default=0, help="存檔用哪一個聲道（從 0 起算）")

    sub.add_parser("devices", help="列出音訊裝置").set_defaults(func=cmd_devices)

    p_check = sub.add_parser("check", help="即時顯示音量，不存檔")
    add_audio_args(p_check)
    p_check.set_defaults(func=cmd_check)

    p_rec = sub.add_parser("record", help="錄一段或多段")
    p_rec.add_argument("--person", required=True, help="錄音者代號：小寫英數字、英文字母開頭，例如 p1")
    p_rec.add_argument("--label", required=True, choices=[label.value for label in SoundLabel])
    p_rec.add_argument("--kind", help="細分類，reject 必填：" + ", ".join(REJECT_KINDS))
    p_rec.add_argument("--duration", type=float, default=DEFAULT_DURATION, help="每段秒數（預設 60）")
    p_rec.add_argument("--takes", type=int, default=1, help="連續錄幾段，段與段之間按 Enter")
    p_rec.add_argument("--countdown", type=int, default=3, help="開始前倒數秒數")
    p_rec.add_argument("--note", default=None, help="寫進 sidecar JSON 的備註，例如擺位變化")
    p_rec.add_argument("--keep-partial", action="store_true", help="Ctrl+C 中斷時保留已錄的部分")
    p_rec.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    add_audio_args(p_rec)
    p_rec.set_defaults(func=cmd_record)

    p_status = sub.add_parser("status", help="統計已錄的資料量")
    p_status.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    p_status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "duration", 1) <= 0 or getattr(args, "takes", 1) < 1:
        sys.exit("--duration 必須大於 0，--takes 至少 1")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
