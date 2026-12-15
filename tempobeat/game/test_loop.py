"""Integration tests for tempobeat.game.loop.
驗證完整遊戲狀態機流轉（TITLE -> SONG_SELECT -> CALIBRATION -> PLAYING -> RESULT -> SONG_SELECT）、
全漏打（All Miss）結算安全性、佇列排空，以及 REJECT 事件只更新指示器不影響判定的行為。
"""

from __future__ import annotations

import json
import queue
from pathlib import Path

import pygame
import pytest

from tempobeat.game.judge import JudgementType
from tempobeat.game.loop import GameLoop, GameState
from tempobeat.shared.events import HitEvent, SoundLabel


@pytest.fixture(autouse=True)
def _init_headless_pygame() -> None:
    """確保測試時不需實體螢幕也能建立 Surface 與 pygame 事件。"""
    pygame.init()
    yield
    pygame.quit()


def _write_test_chart(tmp_path: Path) -> Path:
    """在暫存目錄建立符合契約的最小合法譜面檔。"""
    chart_data = {
        "schema_version": 1,
        "title": "Integration Test Song",
        "artist": "Test",
        "audio": "dummy.ogg",
        "bpm": 120,
        "beats_per_bar": 4,
        "offset_ms": 0,
        "notes": [
            {"beat": 2, "type": "clap"},   # time = 1.0s
            {"beat": 4, "type": "knock"},  # time = 2.0s
        ],
    }
    chart_path = tmp_path / "test_chart.json"
    chart_path.write_text(json.dumps(chart_data), encoding="utf-8")
    return chart_path


def _key_event(key: int) -> pygame.event.Event:
    return pygame.event.Event(pygame.KEYDOWN, key=key)


def test_full_game_lifecycle_with_keyboard_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """模擬玩家從標題畫面一路完成校正、遊玩命中到結算並返回選歌的完整流程。"""
    # 避免寫入真實使用者家目錄的校正設定檔
    cal_file = tmp_path / "cal.json"
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda offset: cal_file.write_text(str(offset)))
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))

    # 模擬播放音樂回傳 song_start = 100.0
    fake_song_start = 100.0
    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        start_in_keyboard_mode=True,
        play_music_fn=lambda _: fake_song_start,
    )

    assert loop.ctx.state == GameState.TITLE

    # 1. 標題 -> 選歌
    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    assert loop.ctx.state == GameState.SONG_SELECT

    # 2. 選歌 -> 延遲校正（啟動節拍器於 t=10.0）
    loop.step([_key_event(pygame.K_RETURN)], now=10.0)
    assert loop.ctx.state == GameState.CALIBRATION
    assert loop.ctx.calibration is not None

    # 模擬玩家在所有正式校正拍點上精準按 F 鍵（零延遲）
    for beat_t in loop.ctx.calibration.beat_times:
        loop.step([_key_event(pygame.K_f)], now=beat_t)

    # 推進時間超過最後一拍的容許窗口，自動完成校正並進入 PLAYING
    end_cal_time = loop.ctx.calibration.beat_times[-1] + 0.5
    loop.step([], now=end_cal_time)
    assert loop.ctx.audio_offset == pytest.approx(0.0)
    assert loop.ctx.state == GameState.PLAYING
    assert loop.ctx.timeline is not None

    # 3. 遊玩階段：分別在 1.0s (101.0) 按 F 拍手、2.0s (102.0) 按 J 敲擊
    loop.step([_key_event(pygame.K_f)], now=101.0)
    assert loop.ctx.last_judgement is not None
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT
    assert loop.ctx.state == GameState.PLAYING

    loop.step([_key_event(pygame.K_j)], now=102.0)
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT
    assert loop.ctx.last_judgement.combo == 2
    # 最後一顆音符打完後應保留 1.5 秒尾奏與特效時間，不會同一幀立刻跳結算
    assert loop.ctx.state == GameState.PLAYING

    loop.step([], now=103.5)
    assert loop.ctx.state == GameState.RESULT

    # 4. 驗證結算統計數據
    tracker = loop.ctx.timeline.judge_engine.tracker
    assert tracker.max_combo == 2
    assert tracker.clap_accuracy == pytest.approx(1.0)
    assert tracker.knock_accuracy == pytest.approx(1.0)

    # 5. 結算 -> 按 Enter 返回選歌畫面
    loop.step([_key_event(pygame.K_RETURN)], now=105.0)
    assert loop.ctx.state == GameState.SONG_SELECT


def test_all_miss_game_finishes_safely_without_zero_division(tmp_path: Path) -> None:
    """驗證整首歌完全不打擊（全 Miss）時仍能正常進入結算且統計屬性不報錯。"""
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((960, 540))

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        play_music_fn=lambda _: 50.0,
    )
    loop.start_song(chart_path)
    assert loop.ctx.state == GameState.PLAYING

    # 直接將時間推進到最後一顆音符（2.0s）超時之後（50.0 + 2.2 = 52.2），再經過 1.5s 收尾延遲
    loop.step([], now=52.2)
    assert loop.ctx.state == GameState.PLAYING
    loop.step([], now=53.7)
    assert loop.ctx.state == GameState.RESULT
    assert loop.ctx.timeline is not None

    tracker = loop.ctx.timeline.judge_engine.tracker
    assert tracker.miss_count == 2
    assert tracker.hp == 3
    assert tracker.combo == 0
    assert tracker.clap_accuracy == 0.0
    assert tracker.knock_accuracy == 0.0
    assert tracker.mean_delta_ms == 0.0


def test_audio_queue_drain_and_reject_indicator_update(tmp_path: Path) -> None:
    """驗證音訊 Queue 事件排空，以及 REJECT 事件會更新偵測指示器但不觸發音符判定。"""
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        start_in_keyboard_mode=False,
        play_music_fn=lambda _: 10.0,
    )
    loop.start_song(chart_path)

    # 音訊 process 在第一顆音符時間點（11.0s）送來一筆 REJECT（例如講話聲）
    reject_ev = HitEvent(t=11.0, label=SoundLabel.REJECT, conf=0.87)
    audio_q.put(reject_ev)

    loop.step([], now=11.01)
    # 偵測指示器必須顯示該筆 REJECT
    assert loop.ctx.last_detection == reject_ev
    # 但音符不應被消耗或判錯
    assert loop.ctx.last_judgement is not None
    assert loop.ctx.last_judgement.judgement == JudgementType.IGNORE
    assert loop.ctx.timeline is not None
    assert loop.ctx.timeline.judge_engine.judged[0] is False