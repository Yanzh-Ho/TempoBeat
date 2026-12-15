"""Unit tests for timeline, calibration, and keyboard simulation."""

from __future__ import annotations

from pathlib import Path

import pygame
import pytest

from tempobeat.game.calibration import (
    CalibrationSession,
    load_audio_offset,
    save_audio_offset,
)
from tempobeat.game.keyboard_input import KeyboardInputHandler
from tempobeat.game.timeline import ChartTimeline
from tempobeat.shared.chart import Chart, Note
from tempobeat.shared.events import HitEvent, SoundLabel


def test_calibration_median_ignores_outliers(tmp_path: Path) -> None:
    """驗證校正邏輯使用中位數計算偏移量，不受單次極端誤觸干擾。"""
    session = CalibrationSession(bpm=120.0, total_beats=5, warmup_beats=1)
    session.start(now=10.0)
    # 正式拍點為 [10.5, 11.0, 11.5, 12.0, 12.5]，中位數應為 0.082s
    simulated_hits = [
        HitEvent(t=10.5 + 0.080, label=SoundLabel.CLAP, conf=0.9),
        HitEvent(t=11.0 + 0.082, label=SoundLabel.CLAP, conf=0.9),
        HitEvent(t=11.5 + 0.085, label=SoundLabel.CLAP, conf=0.9),
        HitEvent(t=12.0 + 0.250, label=SoundLabel.CLAP, conf=0.9),  # 離群誤觸
        HitEvent(t=12.5 + 0.078, label=SoundLabel.CLAP, conf=0.9),
    ]
    for hit in simulated_hits:
        session.record_hit(hit)

    offset = session.compute_offset()
    assert offset == pytest.approx(0.082)

    cfg_path = tmp_path / "cal.json"
    save_audio_offset(offset, path=cfg_path)
    assert load_audio_offset(path=cfg_path) == pytest.approx(0.082)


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

    misses = tl.update(now=103.15)
    assert len(misses) == 1
    assert tl.judge_engine.is_finished is True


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