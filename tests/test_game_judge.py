"""Unit tests for tempobeat.game.judge.
驗證 PERFECT / GOOD 邊界值、EARLY / LATE 提示、WRONG 類型錯誤、REJECT 忽略、
雙音符競爭、超時 MISS 與結算統計指標。
"""

from __future__ import annotations

import pytest

from tempobeat.game.judge import (
    GOOD_WINDOW,
    MISS_GRACE,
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
    """驗證歌曲時間超過 note.time + GOOD_WINDOW + MISS_GRACE 後自動轉為 MISS 並重置 Combo。"""
    engine = JudgeEngine(_make_notes())
    engine.judge_hit(HitEvent(t=1.0, label=SoundLabel.CLAP, conf=1.0), 0.0, 0.0)
    assert engine.tracker.combo == 1

    # 剛過 GOOD_WINDOW 但仍在 MISS_GRACE 緩衝內，尚未判 MISS
    assert engine.update_misses(2.0 + GOOD_WINDOW) == []
    assert engine.update_misses(2.0 + GOOD_WINDOW + MISS_GRACE) == []
    assert engine.judged[1] is False

    # 超過 GOOD_WINDOW + MISS_GRACE 後正式判 MISS
    misses = engine.update_misses(2.0 + GOOD_WINDOW + MISS_GRACE + 0.001)
    assert len(misses) == 1
    assert misses[0].judgement == JudgementType.MISS
    assert misses[0].note_index == 1
    assert engine.tracker.combo == 0
    assert engine.tracker.miss_count == 1


def test_update_misses_respects_audio_offset() -> None:
    """驗證 update_misses 與 judge_hit 使用相同的 audio_offset 時間座標。"""
    # 正向 audio_offset = +80ms（獨立驗證 offset 扣減，將 miss_grace 設為 0）
    engine_pos = JudgeEngine([Note(time=1.0, label=SoundLabel.CLAP, beat=0.0)])
    assert engine_pos.update_misses(1.0 + GOOD_WINDOW + 0.080, audio_offset=0.080, miss_grace=0.0) == []
    assert engine_pos.judged[0] is False
    misses_pos = engine_pos.update_misses(1.0 + GOOD_WINDOW + 0.081, audio_offset=0.080, miss_grace=0.0)
    assert len(misses_pos) == 1
    assert misses_pos[0].judgement == JudgementType.MISS

    # 負向 audio_offset = -50ms
    engine_neg = JudgeEngine([Note(time=1.0, label=SoundLabel.CLAP, beat=0.0)])
    assert engine_neg.update_misses(1.0 + GOOD_WINDOW - 0.050, audio_offset=-0.050, miss_grace=0.0) == []
    misses_neg = engine_neg.update_misses(1.0 + GOOD_WINDOW - 0.049, audio_offset=-0.050, miss_grace=0.0)
    assert len(misses_neg) == 1
    assert misses_neg[0].judgement == JudgementType.MISS


def test_miss_grace_allows_delayed_hit_without_expanding_window() -> None:
    """驗證 MISS_GRACE 允許遲到的合法事件命中，但不會放寬 ±120ms 判定窗口本身。"""
    engine = JudgeEngine(_make_notes())

    # MISS 掃描先跑在 note 0 (1.0s) 的 1.13s（已過 1.12s，但在 grace 內）
    assert engine.update_misses(1.13) == []
    assert engine.judged[0] is False

    # 遲到的合法事件（實際打擊在 1.05s）後到，仍應判定為 PERFECT
    res_delayed = engine.judge_hit(
        HitEvent(t=1.05, label=SoundLabel.CLAP, conf=0.95),
        song_start=0.0,
        audio_offset=0.0,
    )
    assert res_delayed.judgement == JudgementType.PERFECT
    assert res_delayed.note_index == 0

    # note 1 (2.0s) 在 grace 期間收到超過 +120ms 的打擊，仍必須被 IGNORE（窗口不變）
    assert engine.update_misses(2.15) == []
    res_too_late = engine.judge_hit(
        HitEvent(t=2.125, label=SoundLabel.KNOCK, conf=1.0),
        song_start=0.0,
        audio_offset=0.0,
    )
    assert res_too_late.judgement == JudgementType.IGNORE
    assert engine.judged[1] is False

    # 超過 MISS_GRACE 後確實判定為 MISS
    misses = engine.update_misses(2.0 + GOOD_WINDOW + MISS_GRACE + 0.001)
    assert [m.note_index for m in misses] == [1]
    assert misses[0].judgement == JudgementType.MISS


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