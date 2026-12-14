"""把文字格式的譜面原稿轉成遊戲讀的 JSON 譜面，並檢查譜面設計規則。

用法：
    python tools/gen_chart.py charts/src/apt.txt              # 輸出 charts/apt.json
    python tools/gen_chart.py charts/src/apt.txt -o out.json
    python tools/gen_chart.py charts/src/*.txt --check        # 只檢查，不寫檔

原稿格式（一行一小節）：

    # 井號後面是註解
    title: APT.
    artist: ROSÉ & Bruno Mars
    audio: apt.ogg
    bpm: 149
    beats_per_bar: 4
    offset_ms: 368          # 第 0 小節第一拍在音檔中的時間
    start_bar: 0            # 第一行小節的編號；負數表示弱起小節
    min_gap_s: 0.5          # 選填：覆寫「相鄰音符最小間隔」，0 表示不檢查
    switch_gap_beats: 2     # 選填：覆寫「拍手和敲擊切換的最小拍數」，0 表示不檢查
    clap_only_bars: 4       # 選填：覆寫「開頭幾小節只能拍手」，0 表示不檢查

    | C . . . |             # 第 0 小節
    4x | C . C . |          # 同一小節重複 4 次
    @bar 20                 # 跳到第 20 小節（中間的小節沒有音符）
    | C . K . |

- 每小節的格子數必須是 beats_per_bar 的整數倍：4 格是四分音符、8 格是八分音符。
- C = 拍手（clap），K = 敲擊（knock），. 或 - = 空格。
- 小節開頭和結尾的 | 可以省略。

檢查的規則（DESIGN.md §2.7「譜面設計規則」）：
- 相鄰音符間隔 >= 0.5 秒（原稿的 min_gap_s 或 --min-gap 可改）。
- 拍手和敲擊互相切換時，中間至少空 1 拍，也就是兩個音符相距 >= 2 拍（原稿的 switch_gap_beats 可改）。
- 從第一個音符起算的前 4 小節只能有拍手。
- 音符不能落在音檔開始之前；有給 --audio-length 時，也不能落在音檔結束之後。
違反規則時會列出所有問題並以非零狀態結束，不會寫出 JSON。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tempobeat.shared.chart import SCHEMA_VERSION, ChartError, parse_chart  # noqa: E402

_HEADER_KEYS = {"title", "artist", "audio", "bpm", "beats_per_bar", "offset_ms", "start_bar", "min_gap_s", "switch_gap_beats", "clap_only_bars"}
_REQUIRED = {"title", "audio", "bpm", "beats_per_bar", "offset_ms"}
_TOKENS = {"C": "clap", "K": "knock", ".": None, "-": None}

MIN_GAP_S = 0.5
SWITCH_GAP_BEATS = 2
CLAP_ONLY_BARS = 4


class SourceError(ValueError):
    """The chart source text is malformed."""


@dataclass(frozen=True)
class SourceNote:
    beat: Fraction  # beats from beat 0 (first beat of bar 0)
    type: str  # "clap" or "knock"
    line: int  # source line number, for error messages


@dataclass(frozen=True)
class Source:
    header: dict
    notes: list[SourceNote]


def parse_source(text: str, name: str = "<source>") -> Source:
    header: dict = {}
    notes: list[SourceNote] = []
    bar: int | None = None

    def fail(lineno: int, msg: str) -> SourceError:
        return SourceError(f"{name}:{lineno}: {msg}")

    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue

        m = re.fullmatch(r"([a-z_]+)\s*:\s*(.+)", line)
        if m and bar is None:
            key, value = m.group(1), m.group(2).strip()
            if key not in _HEADER_KEYS:
                raise fail(lineno, f"未知的欄位 {key!r}（拼錯了嗎？）")
            if key in header:
                raise fail(lineno, f"欄位 {key!r} 重複")
            header[key] = _header_value(key, value, lambda msg: fail(lineno, msg))
            continue

        if bar is None:
            missing = _REQUIRED - header.keys()
            if missing:
                raise fail(lineno, f"小節開始之前缺少欄位：{sorted(missing)}")
            bar = header.get("start_bar", 0)

        m = re.fullmatch(r"@bar\s+(-?\d+)", line)
        if m:
            target = int(m.group(1))
            if target < bar:
                raise fail(lineno, f"@bar {target} 往回跳了（目前已經到第 {bar} 小節）")
            bar = target
            continue

        m = re.fullmatch(r"(?:(\d+)\s*x\s*)?\|?([^|]*)\|?", line)
        if not m:
            raise fail(lineno, f"看不懂這一行：{raw.strip()!r}")
        repeat = int(m.group(1)) if m.group(1) else 1
        cells = m.group(2).split()
        if not cells:
            raise fail(lineno, "小節是空的；空小節請寫成 | . . . . |")
        bpb = header["beats_per_bar"]
        if len(cells) % bpb:
            raise fail(lineno, f"這小節有 {len(cells)} 格，必須是 {bpb} 的倍數")
        for c in cells:
            if c not in _TOKENS:
                raise fail(lineno, f"不認得的符號 {c!r}；只能用 C、K、. 或 -")
        step = Fraction(bpb, len(cells))
        for _ in range(repeat):
            for i, c in enumerate(cells):
                if _TOKENS[c]:
                    notes.append(SourceNote(bar * bpb + i * step, _TOKENS[c], lineno))
            bar += 1

    if bar is None:
        raise SourceError(f"{name}: 沒有任何小節")
    if not notes:
        raise SourceError(f"{name}: 沒有任何音符")
    return Source(header, notes)


def _header_value(key: str, value: str, fail):
    if key in ("beats_per_bar", "start_bar", "clap_only_bars"):
        try:
            return int(value)
        except ValueError:
            raise fail(f"{key} 必須是整數，拿到 {value!r}") from None
    if key in ("bpm", "offset_ms", "min_gap_s", "switch_gap_beats"):
        try:
            number = float(value)
        except ValueError:
            raise fail(f"{key} 必須是數字，拿到 {value!r}") from None
        return int(number) if number.is_integer() else number
    return value


def to_chart_json(src: Source) -> dict:
    h = src.header
    out = {"schema_version": SCHEMA_VERSION, "title": h["title"]}
    if "artist" in h:
        out["artist"] = h["artist"]
    out.update(
        audio=h["audio"],
        bpm=h["bpm"],
        beats_per_bar=h["beats_per_bar"],
        offset_ms=h["offset_ms"],
        notes=[{"beat": _beat_value(n.beat), "type": n.type} for n in src.notes],
    )
    return out


def _beat_value(beat: Fraction) -> int | float:
    return int(beat) if beat.denominator == 1 else float(beat)


def check_rules(src: Source, min_gap_s: float = MIN_GAP_S, audio_length_s: float | None = None) -> list[str]:
    """回傳所有違反譜面設計規則的問題；沒有問題時回傳空串列。"""
    h = src.header
    min_gap_s = h.get("min_gap_s", min_gap_s)
    switch_gap = h.get("switch_gap_beats", SWITCH_GAP_BEATS)
    clap_only_bars = h.get("clap_only_bars", CLAP_ONLY_BARS)
    sec_per_beat = 60.0 / h["bpm"]
    bpb = h["beats_per_bar"]
    notes = sorted(src.notes, key=lambda n: n.beat)
    problems: list[str] = []

    def where(n: SourceNote) -> str:
        bar, rest = divmod(n.beat, bpb)
        t = h["offset_ms"] / 1000 + float(n.beat) * sec_per_beat
        return f"第 {bar} 小節第 {float(rest) + 1:g} 拍（{t:.2f}s，原稿第 {n.line} 行）"

    for a, b in zip(notes, notes[1:]):
        gap_beats = b.beat - a.beat
        if gap_beats == 0:
            problems.append(f"{where(b)}：同一拍有兩個音符")
            continue
        gap_s = float(gap_beats) * sec_per_beat
        if gap_s < min_gap_s - 1e-9:
            problems.append(f"{where(b)}：和前一個音符只隔 {gap_s:.2f}s，少於 {min_gap_s}s")
        if a.type != b.type and gap_beats < switch_gap:
            problems.append(f"{where(b)}：拍手和敲擊切換，但和前一個音符只隔 {float(gap_beats):g} 拍，至少要 {switch_gap:g} 拍")

    first = notes[0].beat
    for n in notes:
        if n.beat - first >= clap_only_bars * bpb:
            break
        if n.type != "clap":
            problems.append(f"{where(n)}：開頭 {clap_only_bars} 小節只能有拍手")

    for n in notes:
        t = h["offset_ms"] / 1000 + float(n.beat) * sec_per_beat
        if t < 0:
            problems.append(f"{where(n)}：落在音檔開始之前")
        elif audio_length_s is not None and t > audio_length_s:
            problems.append(f"{where(n)}：落在音檔結束（{audio_length_s:.2f}s）之後")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="文字譜面原稿 → JSON 譜面")
    ap.add_argument("sources", nargs="+", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="輸出檔（只能搭配一個原稿）；預設是 charts/<原稿檔名>.json")
    ap.add_argument("--check", action="store_true", help="只檢查，不寫檔")
    ap.add_argument("--min-gap", type=float, default=MIN_GAP_S, help=f"相鄰音符的最小間隔秒數（預設 {MIN_GAP_S}）")
    ap.add_argument("--audio-length", type=float, help="音檔長度（秒），用來檢查音符有沒有超出音檔")
    args = ap.parse_args(argv)
    if args.output and len(args.sources) > 1:
        ap.error("-o 只能搭配一個原稿")

    charts_dir = Path(__file__).resolve().parent.parent / "charts"
    failed = False
    for path in args.sources:
        try:
            src = parse_source(path.read_text(encoding="utf-8"), str(path))
            data = to_chart_json(src)
            chart = parse_chart(data, source=str(path))
        except (SourceError, ChartError) as e:
            print(f"錯誤：{e}", file=sys.stderr)
            failed = True
            continue
        problems = check_rules(src, args.min_gap, args.audio_length)
        if problems:
            print(f"{path}：違反譜面規則 {len(problems)} 處", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            failed = True
            continue
        n_clap = sum(n.label.value == "clap" for n in chart.notes)
        summary = (
            f"{len(chart.notes)} 個音符（拍手 {n_clap}、敲擊 {len(chart.notes) - n_clap}），"
            f"{chart.notes[0].time:.2f}s–{chart.notes[-1].time:.2f}s"
        )
        if args.check:
            print(f"{path}：OK，{summary}")
            continue
        out = args.output or charts_dir / f"{path.stem}.json"
        out.write_text(_dump(data), encoding="utf-8")
        print(f"{path} → {out}：{summary}")
    return 1 if failed else 0


def _dump(data: dict) -> str:
    """一個音符一行，方便看 git diff。"""
    head = {k: v for k, v in data.items() if k != "notes"}
    lines = ["{"]
    for k, v in head.items():
        lines.append(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},")
    lines.append('  "notes": [')
    notes = [f'    {{"beat": {json.dumps(n["beat"])}, "type": "{n["type"]}"}}' for n in data["notes"]]
    lines.append(",\n".join(notes))
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
