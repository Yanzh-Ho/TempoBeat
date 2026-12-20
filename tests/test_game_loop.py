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

from tempobeat.game.calibration import MIN_CALIBRATION_HITS
from tempobeat.game.judge import GOOD_WINDOW, MISS_GRACE, JudgementType
from tempobeat.game.leaderboard import LeaderboardStore
from tempobeat.game.loop import RESULT_MUSIC_FADEOUT_MS, GameLoop, GameState
from tempobeat.shared.events import HitEvent, SoundLabel


@pytest.fixture(autouse=True)
def _init_headless_pygame() -> None:
    """確保測試時不需實體螢幕也能建立 Surface 與 pygame 事件。"""
    pygame.init()
    yield
    pygame.quit()


@pytest.fixture(autouse=True)
def _isolated_leaderboard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GameLoop 預設會建立排行榜資料庫；測試時改放暫存目錄，不寫進家目錄。"""
    monkeypatch.setattr(
        "tempobeat.game.loop.LeaderboardStore",
        lambda: LeaderboardStore(tmp_path / "leaderboard.db"),
    )


def _write_test_chart(
    tmp_path: Path,
    *,
    audio_name: str = "dummy.ogg",
    create_audio: bool = True,
    filename: str = "test_chart.json",
) -> Path:
    """在暫存目錄建立符合契約的最小合法譜面檔（預設同步建立對應空音檔）。"""
    chart_data = {
        "schema_version": 1,
        "title": "Integration Test Song",
        "artist": "Test",
        "audio": audio_name,
        "bpm": 120,
        "beats_per_bar": 4,
        "offset_ms": 0,
        "notes": [
            {"beat": 2, "type": "clap"},   # time = 1.0s
            {"beat": 4, "type": "knock"},  # time = 2.0s
        ],
    }
    chart_path = tmp_path / filename
    chart_path.write_text(json.dumps(chart_data), encoding="utf-8")
    if create_audio:
        (tmp_path / audio_name).write_bytes(b"")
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
    clicks: list[float] = []
    now_box = [0.0]

    def _fake_click() -> float:
        clicks.append(now_box[0])
        return now_box[0]

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: fake_song_start,
        stop_music_fn=lambda _ms: None,
        play_click_fn=_fake_click,
    )

    assert loop.ctx.state == GameState.TITLE

    # 1. 標題 -> 選歌
    now_box[0] = 1.0
    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    assert loop.ctx.state == GameState.SONG_SELECT

    # 2. 選歌 -> 延遲校正（啟動節拍器於 t=10.0）
    now_box[0] = 10.0
    loop.step([_key_event(pygame.K_RETURN)], now=10.0)
    assert loop.ctx.state == GameState.CALIBRATION
    assert loop.ctx.calibration is not None
    assert loop.ctx.calibration_retry_needed is False

    # 模擬玩家在所有正式校正拍點上精準按 F 鍵（零延遲）
    for beat_t in loop.ctx.calibration.beat_times:
        now_box[0] = beat_t
        loop.step([_key_event(pygame.K_f)], now=beat_t)

    # 推進時間超過最後一拍的容許窗口，自動完成校正並進入 PLAYING
    end_cal_time = loop.ctx.calibration.beat_times[-1] + 0.5
    now_box[0] = end_cal_time
    loop.step([], now=end_cal_time)
    assert loop.ctx.audio_offset == pytest.approx(0.0)
    assert loop.ctx.calibration_retry_needed is False
    assert loop.ctx.state == GameState.PLAYING
    assert loop.ctx.timeline is not None
    assert len(clicks) > 0

    # 3. 遊玩階段：分別在 1.0s (101.0) 按 F 拍手、2.0s (102.0) 按 J 敲擊
    loop.step([_key_event(pygame.K_f)], now=101.0)
    assert loop.ctx.last_judgement is not None
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT
    assert loop.ctx.state == GameState.PLAYING

    loop.step([_key_event(pygame.K_j)], now=102.0)
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT
    assert loop.ctx.last_judgement.combo == 2
    assert loop.ctx.state == GameState.PLAYING

    # 等待結算延遲結束後才切換至 RESULT
    loop.step([], now=102.0 + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT

    # 4. 驗證結算統計數據
    tracker = loop.ctx.timeline.judge_engine.tracker
    assert tracker.max_combo == 2
    assert tracker.clap_accuracy == pytest.approx(1.0)
    assert tracker.knock_accuracy == pytest.approx(1.0)

    # 5. 結算 -> 按 Enter 返回選歌畫面
    loop.step([_key_event(pygame.K_RETURN)], now=105.0)
    assert loop.ctx.state == GameState.SONG_SELECT


def test_all_miss_game_finishes_safely_without_zero_division(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證整首歌完全不打擊（全 Miss）時在 MISS_GRACE 過後正常進入結算且不報錯。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((960, 540))

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 50.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)
    assert loop.ctx.state == GameState.PLAYING

    # 52.2 在最後一顆音符（2.0s）的 MISS_GRACE 緩衝內（52.0 + 0.120 + 0.150 = 52.270），尚未結束
    loop.step([], now=52.2)
    assert loop.ctx.state == GameState.PLAYING

    # 超過 GOOD_WINDOW + MISS_GRACE 後結算全部 MISS，待 finish_delay_sec 過後才切換到 RESULT
    miss_finish_t = 50.0 + 2.0 + GOOD_WINDOW + MISS_GRACE + 0.01
    loop.step([], now=miss_finish_t)
    assert loop.ctx.state == GameState.PLAYING

    loop.step([], now=miss_finish_t + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT
    assert loop.ctx.timeline is not None

    tracker = loop.ctx.timeline.judge_engine.tracker
    assert tracker.miss_count == 2
    assert tracker.combo == 0
    assert tracker.clap_accuracy == 0.0
    assert tracker.knock_accuracy == 0.0
    assert tracker.mean_delta_ms == 0.0


def test_audio_queue_drain_and_reject_indicator_update(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證音訊 Queue 事件排空，以及 REJECT 事件會更新偵測指示器但不觸發音符判定。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 10.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)

    # 音訊 process 在第一顆音符時間點（11.0s）送來一筆 REJECT（例如講話聲）
    reject_ev = HitEvent(t=11.0, label=SoundLabel.REJECT, conf=0.87)
    audio_q.put(reject_ev)

    loop.step([], now=11.01)
    # 偵測指示器必須顯示該筆 REJECT
    assert loop.ctx.last_detection == reject_ev
    # 但音符不應被消耗或判錯，且 IGNORE 不會寫入 last_judgement
    assert loop.ctx.last_judgement is None
    assert loop.ctx.timeline is not None
    assert loop.ctx.timeline.judge_engine.judged[0] is False


def test_loop_delayed_hit_from_queue_after_miss_scan_still_scores_perfect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證主迴圈先執行 MISS 掃描後，遲到送達的合法 HitEvent 仍能判 PERFECT。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)

    # 第一幀在 101.13s 尚未收到音訊分類事件，MISS 掃描不應提前消耗 1.0s 音符
    loop.step([], now=101.13)
    assert loop.ctx.timeline is not None
    assert loop.ctx.timeline.judge_engine.judged[0] is False

    # 下一幀（101.15s）收到實際打擊於 101.05s 的遲到事件，應判為 PERFECT
    audio_q.put(HitEvent(t=101.05, label=SoundLabel.CLAP, conf=0.95))
    loop.step([], now=101.15)
    assert loop.ctx.last_judgement is not None
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT
    assert loop.ctx.timeline.judge_engine.judged[0] is True


def test_calibration_too_few_hits_preserves_offset_and_retries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證校正沒拍或拍太少時不覆蓋舊 offset、不存檔，並設定重試旗標重新校正。"""
    saved_offsets: list[float] = []
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.065)
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda offset: saved_offsets.append(offset))

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    clicks: list[float] = []
    current_t = 0.0

    def _record_click() -> float:
        clicks.append(current_t)
        return current_t

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 200.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=_record_click,
    )
    assert loop.ctx.audio_offset == pytest.approx(0.065)

    # 進入校正
    loop.start_calibration(now=10.0)
    first_session = loop.ctx.calibration
    assert first_session is not None
    assert loop.ctx.calibration_retry_needed is False

    # 第一輪只拍 3 下（少於 MIN_CALIBRATION_HITS）
    for beat_t in first_session.beat_times[:3]:
        current_t = beat_t
        loop.step([_key_event(pygame.K_f)], now=beat_t)

    # 超過第一輪結束時間 -> 應保留舊 offset、不存檔、重新啟動校正並標記 retry
    retry_start = first_session.beat_times[-1] + 0.5
    current_t = retry_start
    loop.step([], now=retry_start)

    assert saved_offsets == []
    assert loop.ctx.audio_offset == pytest.approx(0.065)
    assert loop.ctx.state == GameState.CALIBRATION
    assert loop.ctx.calibration_retry_needed is True
    assert loop.ctx.calibration is not None
    assert loop.ctx.calibration is not first_session
    assert loop.ctx.calibration.start_time == pytest.approx(retry_start)

    # 第二輪（重試）拍滿 MIN_CALIBRATION_HITS 下（click 於拍點播、玩家晚 42ms 打擊），應更新 offset、存檔並進入 PLAYING
    retry_session = loop.ctx.calibration
    clicks_before_retry = len(clicks)
    for beat_t in retry_session.beat_times[:MIN_CALIBRATION_HITS]:
        current_t = beat_t
        loop.step([], now=current_t)
        current_t = beat_t + 0.042
        loop.step([_key_event(pygame.K_f)], now=current_t)

    assert len(clicks) > clicks_before_retry  # 重試輪也會重新播節拍器 click

    current_t = retry_session.beat_times[-1] + 0.5
    loop.step([], now=current_t)

    assert len(saved_offsets) == 1
    assert saved_offsets[0] == pytest.approx(0.042)
    assert loop.ctx.audio_offset == pytest.approx(0.042)
    assert loop.ctx.calibration_retry_needed is False
    assert loop.ctx.state == GameState.PLAYING


def test_calibration_plays_metronome_click_on_every_beat_including_warmup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 CALIBRATION 狀態下以 60fps 更新時，每一拍（含預備拍）各播一次 click。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda _offset: None)

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    click_timestamps: list[float] = []
    now_box = [0.0]

    def _record_click_ts() -> float:
        click_timestamps.append(now_box[0])
        return now_box[0]

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=_record_click_ts,
    )

    # 在 TITLE / SONG_SELECT 狀態不會播節拍器 click
    now_box[0] = 1.0
    loop.step([_key_event(pygame.K_RETURN)], now=now_box[0])
    now_box[0] = 10.0
    loop.step([_key_event(pygame.K_RETURN)], now=now_box[0])
    assert loop.ctx.state == GameState.CALIBRATION
    assert click_timestamps == []

    cal = loop.ctx.calibration
    assert cal is not None
    expected_clicks = list(cal.click_times)
    assert len(expected_clicks) == cal.warmup_beats + cal.total_beats

    # 以 60fps 模擬整個校正期間，並在每個正式拍點按 F 完成校正
    dt = 1.0 / 60.0
    hit_idx = 0
    t = 10.0
    end_t = cal.beat_times[-1] + cal.max_match_window + 0.1
    while t <= end_t:
        events: list[pygame.event.Event] = []
        if hit_idx < len(cal.beat_times) and t >= cal.beat_times[hit_idx]:
            events.append(_key_event(pygame.K_f))
            hit_idx += 1
        now_box[0] = t
        loop.step(events, now=t)
        t += dt

    assert loop.ctx.state == GameState.PLAYING
    assert loop.ctx.audio_offset == pytest.approx(0.0)
    assert len(click_timestamps) == len(expected_clicks)
    for actual, expected in zip(click_timestamps, expected_clicks):
        assert actual >= expected - 1e-9
        assert actual - expected < dt + 1e-6

    # 進入 PLAYING 後不再播放節拍器 click
    now_box[0] = 100.5
    loop.step([], now=now_box[0])
    assert len(click_timestamps) == len(expected_clicks)


def test_default_play_click_skips_safely_when_mixer_uninitialized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證預設節拍器播放路徑在 mixer 未初始化時安全略過，初始化後可正常播放。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))

    # 先關閉 mixer，確認不注入 play_click_fn 時也不會報錯且仍回傳 float 時間戳
    pygame.mixer.quit()
    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
    )
    loop.start_calibration(now=10.0)
    assert loop.ctx.calibration is not None
    loop.step([], now=10.0)
    assert loop._click_sound is None
    assert 0 in loop.ctx.calibration.actual_click_times
    assert isinstance(loop.ctx.calibration.actual_click_times[0], float)

    # 重新初始化 dummy mixer 後，下一拍可正常合成並播放 Sound 並記錄時間戳
    pygame.mixer.init()
    loop.step([], now=loop.ctx.calibration.click_times[1])
    assert isinstance(loop._click_sound, pygame.mixer.Sound)
    assert 1 in loop.ctx.calibration.actual_click_times
    assert isinstance(loop.ctx.calibration.actual_click_times[1], float)


def test_loop_calibration_delayed_click_produces_zero_offset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 5b：click 比排定拍點晚 10ms 播出、玩家剛好於實際 click 時間打擊，校正 offset 為 0。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda _offset: None)

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()
    now_box = [0.0]

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: now_box[0],
    )
    loop.start_calibration(now=10.0)
    cal = loop.ctx.calibration
    assert cal is not None

    click_delay = 0.010
    # 每一拍都在「排定時間 + 10ms」才跑到這一幀播出 click
    for click_idx, scheduled_t in enumerate(cal.click_times):
        actual_play_t = scheduled_t + click_delay
        now_box[0] = actual_play_t
        loop.step([], now=actual_play_t)

        # 正式拍：模擬玩家剛好在實際 click 時間打擊，音訊分類結果於 50ms 後送達
        if click_idx >= cal.warmup_beats:
            audio_q.put(HitEvent(t=actual_play_t, label=SoundLabel.CLAP, conf=0.95))
            now_box[0] = actual_play_t + 0.050
            loop.step([], now=actual_play_t + 0.050)

    # 結束校正，audio_offset 應為 0（不是 0.010）
    end_t = cal.beat_times[-1] + cal.max_match_window + 0.05
    now_box[0] = end_t
    loop.step([], now=end_t)
    assert loop.ctx.state == GameState.PLAYING
    assert loop.ctx.audio_offset == pytest.approx(0.0)


def test_stop_music_called_on_result_calibration_and_quit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 7：進入 CALIBRATION 前、進入 RESULT 淡出、收到 QUIT 三個時機皆呼叫 stop_music_fn。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda _offset: None)

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    stop_calls: list[int] = []
    now_box = [0.0]

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda fadeout_ms: stop_calls.append(fadeout_ms),
        play_click_fn=lambda: now_box[0],
    )
    loop.running = True

    # TITLE -> SONG_SELECT（尚未呼叫 stop）
    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    assert stop_calls == []

    # 1. SONG_SELECT -> CALIBRATION：應先立即停止殘留音樂（0ms）
    now_box[0] = 10.0
    loop.step([_key_event(pygame.K_RETURN)], now=10.0)
    assert loop.ctx.state == GameState.CALIBRATION
    assert stop_calls == [0]

    # 完成校正 -> PLAYING
    cal = loop.ctx.calibration
    assert cal is not None
    for beat_t in cal.beat_times:
        now_box[0] = beat_t
        loop.step([_key_event(pygame.K_f)], now=beat_t)
    now_box[0] = cal.beat_times[-1] + 0.5
    loop.step([], now=now_box[0])
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == [0]

    # 2. 打完最後一顆音符後須等待 finish_delay_sec 才淡出音樂（RESULT_MUSIC_FADEOUT_MS）並進 RESULT
    loop.step([_key_event(pygame.K_f)], now=101.0)
    assert loop.ctx.state == GameState.PLAYING
    loop.step([_key_event(pygame.K_j)], now=102.0)
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == [0]

    loop.step([], now=102.0 + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT
    assert stop_calls == [0, RESULT_MUSIC_FADEOUT_MS]

    # 回選歌後再次進入 CALIBRATION：應再次立即停止音樂，避免與節拍器重疊
    # （結算畫面前 1 秒不接受離開，所以等到 104.6 才按）
    loop.step([_key_event(pygame.K_RETURN)], now=104.6)
    assert loop.ctx.state == GameState.SONG_SELECT
    now_box[0] = 103.8
    loop.step([_key_event(pygame.K_RETURN)], now=103.8)
    assert loop.ctx.state == GameState.CALIBRATION
    assert stop_calls == [0, RESULT_MUSIC_FADEOUT_MS, 0]

    # 3. 收到 QUIT 事件：應立即停止音樂並結束主迴圈
    loop.step([pygame.event.Event(pygame.QUIT)], now=104.5)
    assert loop.running is False
    assert stop_calls == [0, RESULT_MUSIC_FADEOUT_MS, 0, 0]


def test_default_stop_music_safe_with_and_without_mixer() -> None:
    """驗證預設 stop_music_fn 在 mixer 未初始化與初始化狀態下皆安全運作。"""
    pygame.mixer.quit()
    GameLoop._default_stop_music(0)
    GameLoop._default_stop_music(RESULT_MUSIC_FADEOUT_MS)

    try:
        pygame.mixer.init()
        GameLoop._default_stop_music(0)
        GameLoop._default_stop_music(RESULT_MUSIC_FADEOUT_MS)
    finally:
        pygame.mixer.quit()


def test_song_select_missing_audio_stays_in_song_select_and_clears_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 8：音檔不存在時停在 SONG_SELECT 並設定 error_message，換選項或成功開始時清掉。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)

    missing_chart = _write_test_chart(
        tmp_path,
        audio_name="missing_song.ogg",
        create_audio=False,
        filename="missing_chart.json",
    )
    valid_chart = _write_test_chart(
        tmp_path,
        audio_name="valid_song.ogg",
        create_audio=True,
        filename="valid_chart.json",
    )
    screen = pygame.Surface((1280, 720))
    stop_calls: list[int] = []

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[missing_chart, valid_chart],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda ms: stop_calls.append(ms),
        play_click_fn=lambda: 0.0,
    )

    # TITLE -> SONG_SELECT
    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    assert loop.ctx.state == GameState.SONG_SELECT
    assert loop.ctx.error_message is None

    # 選到缺音檔的譜面按 Enter -> 留在 SONG_SELECT、不進校正、error_message 寫明缺檔名
    loop.step([_key_event(pygame.K_RETURN)], now=2.0)
    assert loop.ctx.state == GameState.SONG_SELECT
    assert loop.ctx.calibration is None
    assert stop_calls == []
    assert loop.ctx.error_message is not None
    assert "missing_song.ogg" in loop.ctx.error_message

    # 切換選項 -> 清掉 error_message
    loop.step([_key_event(pygame.K_DOWN)], now=3.0)
    assert loop.ctx.selected_chart_index == 1
    assert loop.ctx.error_message is None

    # 切回缺檔項目再次觸發錯誤，接著補上音檔後按 Enter 成功開始 -> 清掉 error_message 並進校正
    loop.step([_key_event(pygame.K_UP)], now=4.0)
    loop.step([_key_event(pygame.K_RETURN)], now=5.0)
    assert loop.ctx.state == GameState.SONG_SELECT
    assert loop.ctx.error_message is not None

    (tmp_path / "missing_song.ogg").write_bytes(b"")
    loop.step([_key_event(pygame.K_RETURN)], now=6.0)
    assert loop.ctx.state == GameState.CALIBRATION
    assert loop.ctx.error_message is None


def test_song_select_malformed_chart_stays_in_song_select(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 8：譜面格式錯誤（ChartError）時留在 SONG_SELECT 並設定 error_message。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)

    bad_chart = tmp_path / "broken_chart.json"
    bad_chart.write_text("{not valid json", encoding="utf-8")
    screen = pygame.Surface((1280, 720))

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[bad_chart],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )

    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    assert loop.ctx.state == GameState.SONG_SELECT

    loop.step([_key_event(pygame.K_RETURN)], now=2.0)
    assert loop.ctx.state == GameState.SONG_SELECT
    assert loop.ctx.calibration is None
    assert loop.ctx.error_message is not None
    assert "broken_chart.json" in loop.ctx.error_message


@pytest.mark.parametrize(
    "exc",
    [
        pygame.error("Failed loading dummy.ogg"),
        FileNotFoundError("dummy.ogg not found"),
        OSError("I/O error"),
    ],
)
def test_start_song_playback_failure_returns_to_song_select(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    """驗證 8：start_song 播放失敗（pygame.error / FileNotFoundError / OSError）時退回 SONG_SELECT 並設定 error_message。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", lambda _offset: None)

    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    now_box = [0.0]

    def _failing_play(_audio_path: Path) -> float:
        raise exc

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=_failing_play,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: now_box[0],
    )

    # 走完選歌 -> 校正 -> 準備開始播歌（模擬校正期間音檔損毀或播放失敗）
    loop.step([_key_event(pygame.K_RETURN)], now=1.0)
    now_box[0] = 10.0
    loop.step([_key_event(pygame.K_RETURN)], now=10.0)
    assert loop.ctx.state == GameState.CALIBRATION

    cal = loop.ctx.calibration
    assert cal is not None
    for beat_t in cal.beat_times:
        now_box[0] = beat_t
        loop.step([_key_event(pygame.K_f)], now=beat_t)

    now_box[0] = cal.beat_times[-1] + 0.5
    loop.step([], now=now_box[0])

    # 播放失敗不得崩潰，必須回到 SONG_SELECT 且填寫 error_message
    assert loop.ctx.state == GameState.SONG_SELECT
    assert loop.ctx.timeline is None
    assert loop.ctx.error_message is not None
    assert "dummy.ogg" in loop.ctx.error_message


def test_finish_delay_before_result_and_reset_on_second_song(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證最後一顆音符判定後會先等待 finish_delay_sec 才淡出進 RESULT，且連玩第二首仍保有完整延遲。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    stop_calls: list[int] = []
    song_starts = iter([100.0, 200.0])

    loop = GameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: next(song_starts),
        stop_music_fn=lambda ms: stop_calls.append(ms),
        play_click_fn=lambda: 0.0,
    )
    assert loop.finish_delay_sec == pytest.approx(1.5)
    assert loop._finish_at is None

    # 第一首：依序命中兩顆音符
    assert loop.start_song(chart_path) is True
    loop.step([_key_event(pygame.K_f)], now=101.0)
    loop.step([_key_event(pygame.K_j)], now=102.0)

    last_judgement = loop.ctx.last_judgement
    assert last_judgement is not None
    assert last_judgement.judgement == JudgementType.PERFECT
    assert last_judgement.note_index == 1
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == []
    assert loop._finish_at == pytest.approx(102.0 + loop.finish_delay_sec)

    # 延遲期間仍是 PLAYING、未停音樂，且保留最後一個判定（即使有額外空打也不覆蓋）
    loop.step([_key_event(pygame.K_f)], now=102.0 + loop.finish_delay_sec - 0.1)
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == []
    assert loop.ctx.last_judgement == last_judgement

    # 時間到才淡出音樂並進 RESULT
    loop.step([], now=102.0 + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT
    assert stop_calls == [RESULT_MUSIC_FADEOUT_MS]

    # 連玩第二首：start_song 必須重設 _finish_at，第二首結尾仍等待完整延遲
    loop.step([_key_event(pygame.K_RETURN)], now=105.0)
    assert loop.ctx.state == GameState.SONG_SELECT

    assert loop.start_song(chart_path) is True
    assert loop._finish_at is None
    assert loop.ctx.state == GameState.PLAYING

    loop.step([_key_event(pygame.K_f)], now=201.0)
    loop.step([_key_event(pygame.K_j)], now=202.0)
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == [RESULT_MUSIC_FADEOUT_MS]
    assert loop._finish_at == pytest.approx(202.0 + loop.finish_delay_sec)

    loop.step([], now=202.0 + loop.finish_delay_sec - 0.1)
    assert loop.ctx.state == GameState.PLAYING
    assert stop_calls == [RESULT_MUSIC_FADEOUT_MS]

    loop.step([], now=202.0 + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT
    assert stop_calls == [RESULT_MUSIC_FADEOUT_MS, RESULT_MUSIC_FADEOUT_MS]


def test_ignore_does_not_overwrite_last_judgement_but_updates_last_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證 PERFECT 之後收到 reject 與窗口外空打時，last_judgement 保留 PERFECT 且 last_detection 持續更新。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)

    # 先命中第一顆音符得到 PERFECT
    perfect_ev = HitEvent(t=101.0, label=SoundLabel.CLAP, conf=0.96)
    audio_q.put(perfect_ev)
    loop.step([], now=101.0)
    perfect_outcome = loop.ctx.last_judgement
    assert perfect_outcome is not None
    assert perfect_outcome.judgement == JudgementType.PERFECT
    assert perfect_outcome.note_index == 0
    assert loop.ctx.last_detection == perfect_ev

    # 接著送出 REJECT：last_detection 更新，last_judgement 仍是該筆 PERFECT
    reject_ev = HitEvent(t=101.3, label=SoundLabel.REJECT, conf=0.84)
    audio_q.put(reject_ev)
    loop.step([], now=101.3)
    assert loop.ctx.last_detection == reject_ev
    assert loop.ctx.last_judgement == perfect_outcome

    # 再送出窗口外的空打（介於 1.0s 與 2.0s 之間）：last_detection 更新，last_judgement 仍是該筆 PERFECT
    empty_ev = HitEvent(t=101.5, label=SoundLabel.CLAP, conf=0.91)
    audio_q.put(empty_ev)
    loop.step([], now=101.5)
    assert loop.ctx.last_detection == empty_ev
    assert loop.ctx.last_judgement == perfect_outcome


def test_late_hit_past_window_surfaces_miss_in_last_judgement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證晚 130ms 打擊（超過判定窗口）時，雖然打擊本身為 IGNORE，last_judgement 仍顯示該音符的 MISS。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_path = _write_test_chart(tmp_path)
    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)

    # 第一顆音符在 1.0s（101.0），晚 130ms（101.13）才打擊 -> 應在同幀呈現該音符的 MISS
    late_ev = HitEvent(t=101.13, label=SoundLabel.CLAP, conf=0.95)
    audio_q.put(late_ev)
    loop.step([], now=101.13)

    assert loop.ctx.last_detection == late_ev
    assert loop.ctx.last_judgement is not None
    assert loop.ctx.last_judgement.judgement == JudgementType.MISS
    assert loop.ctx.last_judgement.note_index == 0
    assert loop.ctx.timeline is not None
    assert loop.ctx.timeline.judge_engine.tracker.miss_count == 1


def test_miss_then_immediate_next_hit_keeps_perfect_across_frames(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """驗證間隔 0.2 秒漏打一顆後馬上命中下一顆時，該幀與後續幀的 last_judgement 都保持 PERFECT。"""
    monkeypatch.setattr("tempobeat.game.loop.load_audio_offset", lambda: 0.0)
    chart_data = {
        "schema_version": 1,
        "title": "Close Notes Test",
        "artist": "Test",
        "audio": "dummy.ogg",
        "bpm": 120,
        "beats_per_bar": 4,
        "offset_ms": 0,
        "notes": [
            {"beat": 2.0, "type": "clap"},   # time = 1.0s
            {"beat": 2.4, "type": "knock"},  # time = 1.2s（間隔 0.2s）
            {"beat": 6.0, "type": "clap"},   # time = 3.0s
        ],
    }
    chart_path = tmp_path / "close_notes.json"
    chart_path.write_text(json.dumps(chart_data), encoding="utf-8")
    (tmp_path / "dummy.ogg").write_bytes(b"")

    screen = pygame.Surface((1280, 720))
    audio_q: queue.Queue[HitEvent] = queue.Queue()

    loop = GameLoop(
        screen=screen,
        hit_queue=audio_q,
        chart_paths=[chart_path],
        music_dir=tmp_path,
        play_music_fn=lambda _: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=lambda: 0.0,
    )
    loop.start_song(chart_path)

    # 漏掉第 0 顆（1.0s），於 1.2s（101.2）準時命中第 1 顆
    audio_q.put(HitEvent(t=101.2, label=SoundLabel.KNOCK, conf=0.96))
    loop.step([], now=101.2)

    perfect_outcome = loop.ctx.last_judgement
    assert perfect_outcome is not None
    assert perfect_outcome.judgement == JudgementType.PERFECT
    assert perfect_outcome.note_index == 1
    assert perfect_outcome.combo == 1
    assert loop.ctx.timeline is not None
    assert loop.ctx.timeline.judge_engine.tracker.miss_count == 1

    # 後續幀（含超過第 0 顆 GOOD_WINDOW + MISS_GRACE 的時刻）不可被舊 MISS 蓋掉
    loop.step([], now=101.22)
    assert loop.ctx.last_judgement == perfect_outcome

    loop.step([], now=101.0 + GOOD_WINDOW + MISS_GRACE + 0.05)
    assert loop.ctx.last_judgement == perfect_outcome
    assert loop.ctx.timeline.judge_engine.tracker.miss_count == 1


def _playing_loop(tmp_path: Path, **kwargs) -> GameLoop:
    """建立一個從 now=100.0 開始遊玩的 GameLoop（音符在 101.0 拍手、102.0 敲擊）。"""
    loop = GameLoop(
        screen=pygame.Surface((1280, 720)),
        hit_queue=None,
        chart_paths=[_write_test_chart(tmp_path)],
        music_dir=tmp_path,
        play_music_fn=lambda _path: 100.0,
        stop_music_fn=lambda _ms: None,
        **kwargs,
    )
    loop.ctx.audio_offset = 0.0
    assert loop.start_song(loop.ctx.available_charts[0])
    return loop


def test_pause_freezes_song_time_and_judging(tmp_path: Path) -> None:
    """暫停期間不會產生 MISS，恢復後音符時間往後順延。"""
    loop = _playing_loop(tmp_path)
    loop.step([_key_event(pygame.K_p)], now=100.5)
    assert loop.ctx.paused
    loop.step([], now=109.0)
    assert loop.ctx.last_judgement is None

    loop.step([_key_event(pygame.K_p)], now=110.5)  # 暫停 10 秒
    assert not loop.ctx.paused
    loop.step([_key_event(pygame.K_f)], now=111.0)
    assert loop.ctx.last_judgement.judgement == JudgementType.PERFECT


def _calibrating_loop(tmp_path: Path, clicks: list[float]) -> GameLoop:
    """進入延遲校正（now=10.0）的主迴圈；clicks 記錄每次播 click 的時間。"""
    current = [0.0]

    def click() -> float:
        clicks.append(current[0])
        return current[0]

    loop = GameLoop(
        screen=pygame.Surface((1280, 720)),
        hit_queue=None,
        chart_paths=[_write_test_chart(tmp_path)],
        music_dir=tmp_path,
        play_music_fn=lambda _path: 100.0,
        stop_music_fn=lambda _ms: None,
        play_click_fn=click,
    )
    step = loop.step

    def step_at(events: list[pygame.event.Event], now: float) -> None:
        current[0] = now
        step(events, now=now)

    loop.step = step_at  # type: ignore[method-assign]
    loop.ctx.audio_offset = 0.0
    loop.start_calibration(now=10.0)
    return loop


@pytest.mark.parametrize(
    "toggle",
    [
        _key_event(pygame.K_ESCAPE),
        _key_event(pygame.K_p),
        pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(1165, 47)),
    ],
    ids=["esc", "p", "button"],
)
def test_calibration_pause_freezes_the_metronome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, toggle: pygame.event.Event
) -> None:
    """校正暫停時不播 click、不收打擊、不會結束；恢復後拍點順延，量到的 offset 不受影響。"""
    saved: list[float] = []
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", saved.append)
    clicks: list[float] = []
    loop = _calibrating_loop(tmp_path, clicks)
    cal = loop.ctx.calibration
    beats = list(cal.beat_times)

    def play(beat_times: list[float]) -> None:
        for t in beat_times:
            loop.step([], now=t)
            loop.step([_key_event(pygame.K_f)], now=t + 0.030)

    play(beats[:6])
    paused_at = beats[5] + 0.2
    loop.step([toggle], now=paused_at)
    assert loop.ctx.paused
    n_clicks = len(clicks)
    for t in (paused_at + 1.0, beats[-1] + 5.0):
        loop.step([_key_event(pygame.K_f)], now=t)
    assert loop.ctx.state == GameState.CALIBRATION
    assert len(clicks) == n_clicks
    assert len(cal.recorded_deltas) == 6

    loop.step([toggle], now=paused_at + 60.0)
    assert not loop.ctx.paused
    play([t + 60.0 for t in beats[6:]])
    assert len(cal.recorded_deltas) == cal.total_beats
    loop.step([], now=beats[-1] + 60.0 + cal.max_match_window + 0.01)
    assert loop.ctx.state == GameState.PLAYING
    assert saved == [pytest.approx(0.030)]


def test_hit_after_resume_is_not_matched_to_a_click_before_the_pause(tmp_path: Path) -> None:
    """暫停前已經播出的 click 是過去的事，恢復後的打擊不能拿來和它比。"""
    loop = _calibrating_loop(tmp_path, [])
    beat = loop.ctx.calibration.beat_times[0]
    loop.step([], now=beat)
    loop.step([_key_event(pygame.K_ESCAPE)], now=beat + 0.05)
    loop.step([_key_event(pygame.K_ESCAPE)], now=beat + 30.0)
    loop.step([_key_event(pygame.K_f)], now=beat + 30.1)
    assert loop.ctx.calibration.recorded_deltas == []


@pytest.mark.parametrize(
    ("key", "state", "user"),
    [
        (pygame.K_q, GameState.SONG_SELECT, "player1"),
        (pygame.K_RETURN, GameState.SONG_SELECT, "player1"),
        (pygame.K_m, GameState.TITLE, None),
    ],
)
def test_leave_calibration_from_pause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: int, state: GameState, user: str | None
) -> None:
    """校正暫停後可以返回選歌（保持登入），或回到主畫面（登出）；不會存 offset。"""
    saved: list[float] = []
    monkeypatch.setattr("tempobeat.game.loop.save_audio_offset", saved.append)
    loop = _calibrating_loop(tmp_path, [])
    loop.ctx.current_user = loop.ctx.auth_username = "player1"

    loop.step([_key_event(key)], now=11.0)  # 沒暫停時，這些鍵沒有作用
    assert loop.ctx.state == GameState.CALIBRATION
    loop.step([_key_event(pygame.K_ESCAPE)], now=12.0)
    loop.step([_key_event(key)], now=13.0)
    assert loop.ctx.state == state
    assert not loop.ctx.paused
    assert loop.ctx.current_user == user
    assert loop.ctx.auth_username == (user or "")
    loop.step([], now=100.0)
    assert loop.ctx.state == state
    assert saved == []


def test_restart_calibration_from_pause(tmp_path: Path) -> None:
    """校正暫停後按 R，從預備拍重新開始。"""
    loop = _calibrating_loop(tmp_path, [])
    old = loop.ctx.calibration
    loop.step([_key_event(pygame.K_ESCAPE)], now=12.0)
    loop.step([_key_event(pygame.K_r)], now=20.0)
    assert loop.ctx.state == GameState.CALIBRATION
    assert not loop.ctx.paused
    assert loop.ctx.calibration is not old
    assert loop.ctx.calibration.start_time == 20.0


def test_failed_restart_from_pause_returns_to_song_select_unpaused(tmp_path: Path) -> None:
    """暫停後按 R 重新開始但載入失敗時，退回選歌並解除暫停。"""
    loop = _playing_loop(tmp_path)
    loop.step([_key_event(pygame.K_p)], now=100.5)
    loop.ctx.available_charts[0].unlink()
    loop.step([_key_event(pygame.K_r)], now=101.0)
    assert loop.ctx.state == GameState.SONG_SELECT
    assert not loop.ctx.paused
    assert loop.ctx.error_message


def test_result_records_score_for_logged_in_user(tmp_path: Path) -> None:
    """登入的玩家打完一首歌，結算時成績只寫入排行榜一次。"""
    store = LeaderboardStore(tmp_path / "scores.db")
    assert store.register_user("Player", "secret")[0]
    notified: list[int] = []
    loop = _playing_loop(
        tmp_path,
        leaderboard_store=store,
        # 通知同步時，成績必須已經寫進資料庫
        on_score_recorded=lambda: notified.append(len(store.get_pending_reports(10))),
    )
    loop.ctx.current_user = "Player"

    loop.step([_key_event(pygame.K_f)], now=101.0)
    loop.step([_key_event(pygame.K_j)], now=102.0)
    loop.step([], now=102.0 + loop.finish_delay_sec)
    loop.step([], now=102.1 + loop.finish_delay_sec)
    assert loop.ctx.state == GameState.RESULT
    assert loop.ctx.last_rank == 1
    assert notified == [1]

    entries = store.get_top_scores("Integration Test Song")
    assert len(entries) == 1
    assert (entries[0].username, entries[0].stars, entries[0].max_combo) == ("Player", 3, 2)
    assert entries[0].score == loop.ctx.timeline.judge_engine.tracker.score


@pytest.mark.parametrize("create_audio", [True, False])
def test_double_knock_confirms_song_only_when_audio_exists(tmp_path: Path, create_audio: bool) -> None:
    """雙擊敲擊選歌也要先檢查音檔：缺檔時留在選歌畫面並顯示錯誤。"""
    hits: queue.Queue[HitEvent] = queue.Queue()
    loop = GameLoop(
        screen=pygame.Surface((1280, 720)),
        hit_queue=hits,
        chart_paths=[_write_test_chart(tmp_path, create_audio=create_audio)],
        music_dir=tmp_path,
        stop_music_fn=lambda _ms: None,
    )
    loop.ctx.state = GameState.SONG_SELECT
    for t in (10.0, 10.3):
        hits.put(HitEvent(t=t, label=SoundLabel.KNOCK, conf=0.9))
    loop.step([], now=10.35)
    if create_audio:
        assert loop.ctx.state == GameState.CALIBRATION
    else:
        assert loop.ctx.state == GameState.SONG_SELECT
        assert loop.ctx.error_message


def test_preview_starts_song_without_audio_file(tmp_path: Path) -> None:
    """UI 預覽程式缺少音檔時仍可無聲遊玩，不會被音檔檢查擋下。"""
    from tempobeat.ui.__main__ import PreviewGameLoop

    loop = PreviewGameLoop(
        screen=pygame.Surface((1280, 720)),
        hit_queue=None,
        chart_paths=[_write_test_chart(tmp_path, create_audio=False)],
        music_dir=tmp_path,
    )
    loop.ctx.state = GameState.SONG_SELECT
    loop.step([_key_event(pygame.K_RETURN)], now=10.0)
    assert loop.ctx.state == GameState.PLAYING


def test_renderer_draws_every_state(tmp_path: Path) -> None:
    """每個畫面（含暫停）都能畫出來，不會因為 GameContext 欄位不合而出錯。"""
    from tempobeat.ui.renderer import TempoBeatRenderer

    screen = pygame.display.set_mode((1280, 720), pygame.HIDDEN)
    renderer = TempoBeatRenderer()
    loop = _playing_loop(tmp_path)
    loop.step([_key_event(pygame.K_f)], now=101.0)
    renderer.render(screen, loop.ctx)
    loop.pause_game(101.2)
    renderer.render(screen, loop.ctx)
    loop.start_calibration(now=200.0)
    loop.pause_game(201.0)
    renderer.render(screen, loop.ctx)
    loop.resume_from_pause(202.0)
    for state in GameState:
        loop.ctx.state = state
        renderer.render(screen, loop.ctx)


def _mic_loop(tmp_path: Path) -> GameLoop:
    loop = GameLoop(
        screen=pygame.Surface((320, 240)),
        hit_queue=queue.Queue(),
        chart_paths=[_write_test_chart(tmp_path)],
        music_dir=tmp_path,
        play_music_fn=lambda _path: 100.0,
        stop_music_fn=lambda _ms: None,
    )
    loop.start_song(loop.ctx.available_charts[0])
    return loop


def test_s_turns_the_microphone_off_and_on(tmp_path: Path) -> None:
    """麥克風關閉時丟掉它的打擊，重新打開後只收新的；F／J 一直有效。"""
    loop = _mic_loop(tmp_path)
    mic_hit = HitEvent(t=100.1, label=SoundLabel.KNOCK, conf=0.9)
    assert loop.ctx.mic_on

    loop.hit_queue.put(mic_hit)
    loop.step([_key_event(pygame.K_s)], now=100.1)
    assert not loop.ctx.mic_on
    assert loop.ctx.last_detection is None
    loop.step([_key_event(pygame.K_f)], now=100.2)
    assert loop.ctx.last_detection == HitEvent(t=100.2, label=SoundLabel.CLAP, conf=1.0)

    loop.step([_key_event(pygame.K_s)], now=100.3)
    assert loop.ctx.mic_on
    assert loop.ctx.last_detection.label == SoundLabel.CLAP  # 關閉時的打擊沒有累積下來
    loop.hit_queue.put(mic_hit)
    loop.step([], now=100.4)
    assert loop.ctx.last_detection == mic_hit
    loop.step([_key_event(pygame.K_f)], now=100.5)
    assert loop.ctx.last_detection.label == SoundLabel.CLAP


def test_s_does_nothing_without_a_microphone(tmp_path: Path) -> None:
    loop = _playing_loop(tmp_path)
    assert not loop.ctx.mic_available
    loop.step([_key_event(pygame.K_s)], now=100.1)
    assert not loop.ctx.mic_on


def test_typing_on_the_login_screen_does_not_toggle_the_microphone(tmp_path: Path) -> None:
    """帳號或密碼裡的 S 只是文字；離開登入畫面後，S 才會開關麥克風。"""
    loop = _mic_loop(tmp_path)
    loop._enter_auth()
    loop.step([_key_event(pygame.K_s), pygame.event.Event(pygame.TEXTINPUT, text="s")], now=100.1)
    assert loop.ctx.auth_username == "s"
    assert loop.ctx.mic_on

    loop.ctx.state = GameState.SONG_SELECT
    loop.step([_key_event(pygame.K_s)], now=100.2)
    assert not loop.ctx.mic_on


def test_key_hints_and_microphone_status_are_drawn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """選歌、校正、遊玩畫面都要顯示按鍵提示和麥克風狀態。"""
    from tempobeat.ui.renderer import TempoBeatRenderer

    screen = pygame.display.set_mode((1280, 720), pygame.HIDDEN)
    renderer = TempoBeatRenderer()
    drawn: list[str] = []
    draw_text = renderer._draw_text

    def record(screen, text, *args, **kwargs):
        drawn.append(text)
        return draw_text(screen, text, *args, **kwargs)

    monkeypatch.setattr(renderer, "_draw_text", record)
    loop = _mic_loop(tmp_path)
    loop.start_calibration(now=200.0)

    hints = {
        GameState.SONG_SELECT: "F 拍手、J 拍桌",
        GameState.CALIBRATION: "按 F 或 J",
        GameState.PLAYING: "拍手 [F]",
    }
    statuses = {
        (True, True): "麥克風：開 [S]",
        (True, False): "麥克風：關 [S]",
        (False, False): "麥克風：無法使用",
    }
    for (loop.ctx.mic_available, loop.ctx.mic_on), status in statuses.items():
        for state, hint in hints.items():
            loop.ctx.state = state
            drawn.clear()
            renderer.render(screen, loop.ctx)
            assert any(hint in text for text in drawn), state
            assert any(status in text for text in drawn), (state, status)


@pytest.mark.parametrize("state", [GameState.TITLE, GameState.RESULT])
@pytest.mark.parametrize("use_mic", [True, False])
def test_double_knock_works_like_enter(tmp_path: Path, state: GameState, use_mic: bool) -> None:
    """標題和結算畫面：敲桌兩下等於按 Enter；只敲一下，或兩下隔太久，都不算。"""
    loop = _mic_loop(tmp_path)
    loop.ctx.state = state

    def knock(t: float) -> None:
        if use_mic:
            loop.hit_queue.put(HitEvent(t=t, label=SoundLabel.KNOCK, conf=0.9))
            loop.step([], now=t)
        else:
            loop.step([_key_event(pygame.K_j)], now=t)

    knock(100.0)
    knock(100.0 + loop.double_knock_window_sec + 0.1)
    assert loop.ctx.state == state
    knock(110.0)
    assert loop.ctx.state == state
    knock(110.3)
    assert loop.ctx.state == GameState.SONG_SELECT
