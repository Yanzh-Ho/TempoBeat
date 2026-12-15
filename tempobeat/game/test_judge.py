"""Unit tests for tempobeat.game.judge.
驗證 PERFECT / GOOD 邊界值、EARLY / LATE 提示、WRONG 類型錯誤、REJECT 忽略、
雙音符競爭、超時 MISS 與結算統計指標。
"""

from __future__ import annotations

import pytest

from tempobeat.game.judge import (
    JudgeEngine,
    JudgementType,
    TimingOffsetHint,
)
from tempobeat.shared.chart import Note
from tempobeat.shared.events import HitEvent, SoundLabel


def _make_notes() -> list[Note]:
    return [
        Note(time=1.000, label=SoundLabel.CLAP, beat=0.0),
        Note(time=2.000, label=SoundLabel.KNOCK, beat=2.0),
        Note(time=3.000, label=SoundLabel.CLAP, beat=4.0),
    ]


def test_perfect_within_60ms_window() -> None:
    """驗證 ±60ms 邊界內皆判定為 PERFECT 且正確累計連擊與分數。"""
    engine = JudgeEngine(_make_notes())
    song_start = 10.0
    audio_offset = 0.050

    # 精準命中：11.050 - 10.0 - 0.050 == 1.000s
    ev1 = HitEvent(t=11.050, label=SoundLabel.CLAP, conf=0.95)
    res1 = engine.judge_hit(ev1, song_start=song_start, audio_offset=audio_offset)
    assert res1.judgement == JudgementType.PERFECT
    assert res1.note_index == 0
    assert res1.timing_hint == TimingOffsetHint.NONE
    assert res1.combo == 1
    assert res1.score_added == 1000

    # 壓線 +60ms 仍為 PERFECT
    ev2 = HitEvent(t=12.050 + 0.060, label=SoundLabel.KNOCK, conf=0.90)
    res2 = engine.judge_hit(ev2, song_start=song_start, audio_offset=audio_offset)
    assert res2.judgement == JudgementType.PERFECT
    assert res2.combo == 2


def test_good_early_and_late_hints() -> None:
    """驗證 60ms ~ 120ms 區間判定為 GOOD，且正確標註 EARLY 或 LATE。"""
    engine = JudgeEngine(_make_notes())

    # 提早 80ms -> GOOD + EARLY
    ev_early = HitEvent(t=1.000 - 0.080, label=SoundLabel.CLAP, conf=0.92)
    res_early = engine.judge_hit(ev_early, song_start=0.0, audio_offset=0.0)
    assert res_early.judgement == JudgementType.GOOD
    assert res_early.timing_hint == TimingOffsetHint.EARLY
    assert res_early.delta == pytest.approx(-0.080)
    assert res_early.combo == 1

    # 延遲 120ms 邊界 -> GOOD + LATE
    ev_late = HitEvent(t=2.000 + 0.120, label=SoundLabel.KNOCK, conf=0.88)
    res_late = engine.judge_hit(ev_late, song_start=0.0, audio_offset=0.0)
    assert res_late.judgement == JudgementType.GOOD
    assert res_late.timing_hint == TimingOffsetHint.LATE
    assert res_late.delta == pytest.approx(0.120)
    assert res_late.combo == 2


def test_wrong_type_consumes_note_and_resets_combo() -> None:
    """驗證時間內打錯類型（如該敲擊卻拍手）會消耗音符、判 WRONG 並歸零 Combo。"""
    engine = JudgeEngine(_make_notes())

    engine.judge_hit(HitEvent(t=1.0, label=SoundLabel.CLAP, conf=1.0), 0.0, 0.0)
    assert engine.tracker.combo == 1

    res_wrong = engine.judge_hit(HitEvent(t=2.01, label=SoundLabel.CLAP, conf=0.9), 0.0, 0.0)
    assert res_wrong.judgement == JudgementType.WRONG
    assert res_wrong.note_index == 1
    assert res_wrong.combo == 0
    assert engine.judged[1] is True

    # 已被消耗的音符不可重複判定
    res_again = engine.judge_hit(HitEvent(t=2.02, label=SoundLabel.KNOCK, conf=1.0), 0.0, 0.0)
    assert res_again.judgement == JudgementType.IGNORE


def test_reject_and_empty_hit_are_ignored() -> None:
    """驗證 REJECT 事件與窗口外空打皆被忽略，不影響未判定的音符。"""
    engine = JudgeEngine(_make_notes())

    res_reject = engine.judge_hit(HitEvent(t=1.0, label=SoundLabel.REJECT, conf=0.99), 0.0, 0.0)
    assert res_reject.judgement == JudgementType.IGNORE
    assert engine.judged[0] is False

    res_far = engine.judge_hit(HitEvent(t=1.121, label=SoundLabel.CLAP, conf=1.0), 0.0, 0.0)
    assert res_far.judgement == JudgementType.IGNORE
    assert engine.judged[0] is False


def test_closest_note_wins_when_windows_overlap() -> None:
    """驗證相鄰兩顆音符判定窗口重疊時，優先命中時間差最小的那一顆。"""
    notes = [
        Note(time=1.00, label=SoundLabel.CLAP, beat=0.0),
        Note(time=1.18, label=SoundLabel.KNOCK, beat=0.5),
    ]
    engine = JudgeEngine(notes)

    res = engine.judge_hit(HitEvent(t=1.11, label=SoundLabel.KNOCK, conf=1.0), 0.0, 0.0)
    assert res.judgement == JudgementType.GOOD
    assert res.note_index == 1
    assert engine.judged[0] is False
    assert engine.judged[1] is True


def test_auto_miss_after_window_passes() -> None:
    """驗證歌曲時間超過 note.time + 0.120s 後自動轉為 MISS 並重置 Combo。"""
    engine = JudgeEngine(_make_notes())
    engine.judge_hit(HitEvent(t=1.0, label=SoundLabel.CLAP, conf=1.0), 0.0, 0.0)
    assert engine.tracker.combo == 1

    assert engine.update_misses(2.120) == []
    assert engine.judged[1] is False

    misses = engine.update_misses(2.121)
    assert len(misses) == 1
    assert misses[0].judgement == JudgementType.MISS
    assert misses[0].note_index == 1
    assert engine.tracker.combo == 0
    assert engine.tracker.miss_count == 1


def test_postgame_statistics_and_combo_milestone() -> None:
    """驗證結算統計：各類型命中率、平均偏差（ms）與 50 Combo 里程碑觸發。"""
    notes = [
        Note(time=float(i + 1), label=SoundLabel.CLAP if i % 2 == 0 else SoundLabel.KNOCK, beat=float(i))
        for i in range(50)
    ]
    engine = JudgeEngine(notes)

    milestone_hits = 0
    for i, note in enumerate(notes):
        offset = 0.010 if i % 2 == 0 else 0.020
        res = engine.judge_hit(HitEvent(t=note.time + offset, label=note.label, conf=1.0), 0.0, 0.0)
        if res.reached_combo_milestone:
            milestone_hits += 1

    assert milestone_hits == 1
    assert engine.tracker.combo == 50
    assert engine.tracker.max_combo == 50
    assert engine.tracker.clap_accuracy == pytest.approx(1.0)
    assert engine.tracker.knock_accuracy == pytest.approx(1.0)
    assert engine.tracker.mean_delta_ms == pytest.approx(15.0)
    assert engine.is_finished is True