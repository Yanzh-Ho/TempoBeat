"""Unit tests for timeline, calibration, and keyboard simulation."""

from __future__ import annotations

from pathlib import Path

import pygame
import pytest

from tempobeat.game.calibration import (
    MIN_CALIBRATION_HITS,
    CalibrationSession,
    build_metronome_click_sound,
    load_audio_offset,
    save_audio_offset,
)
from tempobeat.game.judge import GOOD_WINDOW, MISS_GRACE, JudgementType
from tempobeat.game.keyboard_input import KeyboardInputHandler
from tempobeat.game.timeline import ChartTimeline
from tempobeat.shared.chart import Chart, Note
from tempobeat.shared.events import HitEvent, SoundLabel


def test_calibration_median_ignores_outliers(tmp_path: Path) -> None:
    """驗證校正邏輯使用中位數計算偏移量，不受單次極端誤觸干擾。"""
    session = CalibrationSession(bpm=120.0, total_beats=9, warmup_beats=1)
    session.start(now=10.0)
    # 9 筆有效命中（>= MIN_CALIBRATION_HITS），含 1 筆離群誤觸，中位數應為 0.082s
    deltas = [0.078, 0.079, 0.080, 0.081, 0.082, 0.083, 0.084, 0.085, 0.250]
    for beat_t, delta in zip(session.beat_times, deltas):
        session.record_hit(HitEvent(t=beat_t + delta, label=SoundLabel.CLAP, conf=0.9))

    offset = session.compute_offset()
    assert offset is not None
    assert offset == pytest.approx(0.082)

    cfg_path = tmp_path / "cal.json"
    save_audio_offset(offset, path=cfg_path)
    assert load_audio_offset(path=cfg_path) == pytest.approx(0.082)


def test_calibration_compute_offset_requires_min_hits() -> None:
    """驗證校正有效命中數不足 MIN_CALIBRATION_HITS 時回傳 None，達標才回傳中位數。"""
    session = CalibrationSession(bpm=120.0, total_beats=16, warmup_beats=4)
    session.start(now=10.0)

    # 0 筆命中 -> None
    assert session.has_enough_hits is False
    assert session.compute_offset() is None

    # 命中 MIN_CALIBRATION_HITS - 1 次仍不足 -> None
    for beat_t in session.beat_times[: MIN_CALIBRATION_HITS - 1]:
        session.record_hit(HitEvent(t=beat_t + 0.050, label=SoundLabel.CLAP, conf=0.9))
    assert session.has_enough_hits is False
    assert session.compute_offset() is None

    # 補到剛好 MIN_CALIBRATION_HITS 次 -> 有效，回傳中位數
    session.record_hit(
        HitEvent(
            t=session.beat_times[MIN_CALIBRATION_HITS - 1] + 0.050,
            label=SoundLabel.CLAP,
            conf=0.9,
        )
    )
    assert session.has_enough_hits is True
    assert session.compute_offset() == pytest.approx(0.050)


def test_calibration_consume_due_click_covers_warmup_and_beats_once() -> None:
    """驗證節拍器 click 涵蓋所有預備拍與正式拍，回傳對應索引且每一拍只觸發一次。"""
    session = CalibrationSession(bpm=120.0, total_beats=4, warmup_beats=2)
    session.start(now=10.0)

    assert len(session.click_times) == 6
    assert session.click_times == pytest.approx([10.0, 10.5, 11.0, 11.5, 12.0, 12.5])
    assert session.beat_times == pytest.approx([11.0, 11.5, 12.0, 12.5])

    # 開始前不觸發
    assert session.consume_due_click(9.99) is None

    # 每一拍到達時回傳對應索引，同一拍區間內重複查詢不再觸發
    triggered_indices: list[int] = []
    for beat_t in session.click_times:
        due_idx = session.consume_due_click(beat_t)
        assert due_idx is not None
        triggered_indices.append(due_idx)
        assert session.consume_due_click(beat_t) is None
        assert session.consume_due_click(beat_t + 0.1) is None

    assert triggered_indices == list(range(len(session.click_times)))
    # 全部拍點播完後不再觸發
    assert session.consume_due_click(13.0) is None


def test_calibration_record_hit_uses_actual_click_time() -> None:
    """驗證 click 比排定時間晚 10ms 播出、玩家於實際 click 時間打擊時，compute_offset 為 0。"""
    session = CalibrationSession(bpm=120.0, total_beats=10, warmup_beats=2)
    session.start(now=10.0)

    click_delay = 0.010
    for scheduled_t in session.click_times:
        actual_t = scheduled_t + click_delay
        due_idx = session.consume_due_click(actual_t)
        assert due_idx is not None
        session.mark_click_played(due_idx, actual_t)

    # 玩家剛好在每個正式拍的實際 click 播放時間打擊
    for beat_t in session.beat_times:
        delta = session.record_hit(
            HitEvent(t=beat_t + click_delay, label=SoundLabel.CLAP, conf=0.95)
        )
        assert delta == pytest.approx(0.0)

    offset = session.compute_offset()
    assert offset is not None
    assert offset == pytest.approx(0.0)


def test_calibration_multi_beat_catchup_only_marks_played_beat() -> None:
    """驗證同一幀補到多拍時只回傳最後一拍，未播出的跳過拍維持使用排定時間。"""
    session = CalibrationSession(bpm=120.0, total_beats=4, warmup_beats=2)
    session.start(now=10.0)
    # click_times: [10.0 (w0), 10.5 (w1), 11.0 (b0), 11.5 (b1), 12.0 (b2), 12.5 (b3)]

    # 一次跨過前 4 拍（索引 0..3），只應播一次並回傳最後一拍索引 3（對應正式拍 b1）
    actual_b1_time = 11.515
    due_idx = session.consume_due_click(actual_b1_time)
    assert due_idx == 3
    assert session.consume_due_click(11.520) is None

    session.mark_click_played(due_idx, actual_b1_time)
    assert session.actual_click_times == {3: actual_b1_time}

    # 正式拍 b0（索引 2）未實際播出 -> 沿用排定時間 11.0
    assert session.get_beat_time(0) == pytest.approx(11.0)
    # 正式拍 b1（索引 3）已播出 -> 使用實際播放時間 11.515
    assert session.get_beat_time(1) == pytest.approx(actual_b1_time)

    delta_b0 = session.record_hit(HitEvent(t=11.0, label=SoundLabel.CLAP, conf=1.0))
    delta_b1 = session.record_hit(HitEvent(t=actual_b1_time, label=SoundLabel.CLAP, conf=1.0))
    assert delta_b0 == pytest.approx(0.0)
    assert delta_b1 == pytest.approx(0.0)


def test_build_metronome_click_sound_with_and_without_mixer() -> None:
    """驗證節拍器 click 合成在 mixer 初始化（單/雙聲道）與未初始化時皆安全運作。"""
    pygame.mixer.quit()
    assert build_metronome_click_sound() is None

    try:
        pygame.mixer.init(frequency=44100, size=-16, channels=2)
        stereo_sound = build_metronome_click_sound()
        assert isinstance(stereo_sound, pygame.mixer.Sound)
        assert stereo_sound.get_length() == pytest.approx(0.025, abs=0.005)
        pygame.mixer.quit()

        pygame.mixer.init(frequency=44100, size=-16, channels=1)
        mono_sound = build_metronome_click_sound()
        assert isinstance(mono_sound, pygame.mixer.Sound)
        assert mono_sound.get_length() == pytest.approx(0.025, abs=0.005)
    finally:
        pygame.mixer.quit()


def test_timeline_miss_scan_respects_positive_audio_offset() -> None:
    """重現案例 1：正 audio_offset 時，MISS 掃描必須扣除 audio_offset 避免提早吃掉音符。"""
    chart = Chart(
        title="Offset Test",
        artist=None,
        audio="test.ogg",
        bpm=120.0,
        beats_per_bar=4,
        offset_ms=0.0,
        notes=(
            Note(time=1.0, label=SoundLabel.CLAP, beat=2.0),
            Note(time=2.0, label=SoundLabel.KNOCK, beat=4.0),
        ),
    )
    tl = ChartTimeline(chart=chart, audio_offset=0.080)
    tl.start(now=100.0)

    # 101.125 在未扣 offset 前已 > 101.120，修正後不應判 MISS
    assert tl.update(now=101.125) == []
    outcome = tl.handle_hit(HitEvent(t=101.08, label=SoundLabel.CLAP, conf=1.0))
    assert outcome.judgement == JudgementType.PERFECT
    assert outcome.delta == pytest.approx(0.0)

    # 第二顆音符（2.0s）要超過 100.0 + 2.0 + GOOD_WINDOW + 0.080 + MISS_GRACE 才判 MISS
    boundary = 100.0 + 2.0 + GOOD_WINDOW + 0.080 + MISS_GRACE
    assert tl.update(now=boundary) == []
    misses = tl.update(now=boundary + 0.001)
    assert len(misses) == 1
    assert misses[0].judgement == JudgementType.MISS
    assert misses[0].note_index == 1


def test_timeline_miss_grace_handles_delayed_hit_event() -> None:
    """重現案例 2：MISS 掃描先跑於分類延遲期間，遲到的 HitEvent 後到仍可判 PERFECT。"""
    chart = Chart(
        title="Grace Test",
        artist=None,
        audio="test.ogg",
        bpm=120.0,
        beats_per_bar=4,
        offset_ms=0.0,
        notes=(
            Note(time=1.0, label=SoundLabel.CLAP, beat=2.0),
            Note(time=2.0, label=SoundLabel.KNOCK, beat=4.0),
        ),
    )
    tl = ChartTimeline(chart=chart, audio_offset=0.0)
    tl.start(now=100.0)

    # 先跑 update(101.13)，仍在 MISS_GRACE 緩衝內，不應消耗音符
    assert tl.update(now=101.13) == []
    # 分類完成後送達的遲到事件（onset 在 101.05）應判定為 PERFECT
    outcome = tl.handle_hit(HitEvent(t=101.05, label=SoundLabel.CLAP, conf=0.95))
    assert outcome.judgement == JudgementType.PERFECT
    assert outcome.delta == pytest.approx(0.05)

    # 第二顆音符未打擊，超過 100.0 + 2.0 + GOOD_WINDOW + MISS_GRACE 後才判 MISS
    boundary = 100.0 + 2.0 + GOOD_WINDOW + MISS_GRACE
    assert tl.update(now=boundary) == []
    misses = tl.update(now=boundary + 0.001)
    assert len(misses) == 1
    assert misses[0].judgement == JudgementType.MISS
    assert misses[0].note_index == 1


def test_timeline_visible_notes_and_progression() -> None:
    """驗證時間軸能正確篩選畫面可視音符並推進超時 MISS 狀態。"""
    chart = Chart(
        title="Test",
        artist=None,
        audio="test.ogg",
        bpm=120.0,
        beats_per_bar=4,
        offset_ms=0.0,
        notes=(
            Note(time=1.0, label=SoundLabel.CLAP, beat=2.0),
            Note(time=3.0, label=SoundLabel.KNOCK, beat=6.0),
        ),
    )
    tl = ChartTimeline(chart=chart, audio_offset=0.0)
    tl.start(now=100.0)

    visible = tl.get_visible_notes(now=100.5, lookahead_sec=2.0)
    assert len(visible) == 1
    assert visible[0].index == 0
    assert visible[0].time_until_hit == pytest.approx(0.5)

    outcome = tl.handle_hit(HitEvent(t=101.0, label=SoundLabel.CLAP, conf=1.0))
    assert outcome.combo == 1

    # 103.15 仍在 MISS_GRACE 內，超過 103.0 + GOOD_WINDOW + MISS_GRACE 後才結算 MISS
    assert tl.update(now=103.15) == []
    misses = tl.update(now=103.0 + GOOD_WINDOW + MISS_GRACE + 0.01)
    assert len(misses) == 1
    assert tl.judge_engine.is_finished is True


@pytest.mark.parametrize("audio_offset", [0.15, -0.05])
def test_timeline_visual_and_judgement_aligned_with_audio_offset(
    audio_offset: float,
) -> None:
    """驗證 audio_offset 為正/負值時，畫面音符到達判定線與判定對齊，且 MISS 只扣一次 offset。"""
    chart = Chart(
        title="Offset Alignment Test",
        artist=None,
        audio="test.ogg",
        bpm=120.0,
        beats_per_bar=4,
        offset_ms=0.0,
        notes=(
            Note(time=1.0, label=SoundLabel.CLAP, beat=2.0),
            Note(time=2.0, label=SoundLabel.KNOCK, beat=4.0),
        ),
    )
    song_start = 100.0
    tl = ChartTimeline(chart=chart, audio_offset=audio_offset)
    tl.start(now=song_start)

    # 第一顆音符在 time_until_hit == 0 的時刻打擊，應為 PERFECT 且 delta 約 0
    hit_now = song_start + chart.notes[0].time + audio_offset
    visible = tl.get_visible_notes(now=hit_now)
    note0_visible = [v for v in visible if v.index == 0]
    assert len(note0_visible) == 1
    assert note0_visible[0].time_until_hit == pytest.approx(0.0)

    outcome = tl.handle_hit(HitEvent(t=hit_now, label=SoundLabel.CLAP, conf=1.0))
    assert outcome.judgement == JudgementType.PERFECT
    assert outcome.note_index == 0
    assert outcome.delta == pytest.approx(0.0)

    # 第二顆音符漏打：MISS 宣告時間只扣一次 offset（song_start + note.time + offset + GOOD_WINDOW + MISS_GRACE 前後）
    miss_boundary = song_start + chart.notes[1].time + audio_offset + GOOD_WINDOW + MISS_GRACE
    assert tl.update(now=miss_boundary - 0.001) == []
    assert tl.update(now=miss_boundary) == []
    assert tl.judge_engine.judged[1] is False

    misses = tl.update(now=miss_boundary + 0.001)
    assert len(misses) == 1
    assert misses[0].judgement == JudgementType.MISS
    assert misses[0].note_index == 1


def test_keyboard_handler_toggle_and_mapping() -> None:
    """驗證 F2 切換鍵盤備援開關，以及 F/J 鍵正確產生 CLAP/KNOCK 事件。"""
    handler = KeyboardInputHandler(enabled=False, toggle_key=pygame.K_F2)

    ev_f = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_f)
    ev_j = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_j)
    ev_toggle = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F2)

    assert handler.process_pygame_events([ev_f, ev_j], now=5.0) == []

    hits = handler.process_pygame_events([ev_toggle, ev_f, ev_j], now=5.5)
    assert handler.enabled is True
    assert len(hits) == 2
    assert hits[0] == HitEvent(t=5.5, label=SoundLabel.CLAP, conf=1.0)
    assert hits[1] == HitEvent(t=5.5, label=SoundLabel.KNOCK, conf=1.0)
