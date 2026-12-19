"""Main game state machine and loop coordinator for TempoBeat.
串接完整遊戲流程：標題 -> 選歌 -> 延遲校正 -> 遊玩 -> 結算，
並將唯讀狀態封裝於 GameContext 提供給 UI 模組（tempobeat/ui/）渲染。
"""

from __future__ import annotations

import queue
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol

import pygame

from tempobeat.game.calibration import (
    CalibrationSession,
    build_metronome_click_sound,
    load_audio_offset,
    save_audio_offset,
)
from tempobeat.game.judge import JudgeOutcome, JudgementType
from tempobeat.game.keyboard_input import KeyboardInputHandler
from tempobeat.game.timeline import ChartTimeline
from tempobeat.shared.chart import Chart, ChartError, load_chart
from tempobeat.shared.events import HitEvent

# 進入結算畫面時淡出背景音樂的毫秒數
RESULT_MUSIC_FADEOUT_MS: int = 1000


class GameState(str, Enum):
    TITLE = "TITLE"              # 標題畫面
    SONG_SELECT = "SONG_SELECT"  # 選歌畫面（2 首）
    CALIBRATION = "CALIBRATION"  # 延遲校正畫面（15 秒節拍器）
    PLAYING = "PLAYING"          # 正式遊玩中
    RESULT = "RESULT"            # 結算畫面


@dataclass
class GameContext:
    """暴露給 UI 渲染器的唯讀遊戲狀態快照。"""

    state: GameState = GameState.TITLE
    available_charts: list[Path] = None  # type: ignore[assignment]
    selected_chart_index: int = 0
    audio_offset: float = 0.0
    keyboard_mode: bool = False
    last_detection: HitEvent | None = None    # 供判定線旁的偵測指示器顯示（含 reject）
    last_judgement: JudgeOutcome | None = None  # 供彈出判定文字與特效
    calibration: CalibrationSession | None = None
    calibration_retry_needed: bool = False  # 校正有效拍數不足而重試時為 True，供 UI 顯示「拍太少，請再試一次」
    timeline: ChartTimeline | None = None
    error_message: str | None = None        # 載入譜面或播放音檔失敗時的提示訊息，供 UI 顯示

    def __post_init__(self) -> None:
        if self.available_charts is None:
            self.available_charts = []


class RendererProtocol(Protocol):
    """UI 模組（角色 D）需實作的繪圖介面契約。"""

    def render(self, screen: pygame.Surface, ctx: GameContext) -> None:
        ...


class GameLoop:
    """60fps 主迴圈控制器：排空音訊佇列與鍵盤事件、推進狀態機與判定。"""

    def __init__(
        self,
        screen: pygame.Surface,
        hit_queue: queue.Queue[HitEvent] | None,
        chart_paths: list[Path],
        music_dir: Path = Path("assets/music"),
        renderer: RendererProtocol | None = None,
        fps: int = 60,
        start_in_keyboard_mode: bool = False,
        play_music_fn: Callable[[Path], float] | None = None,
        stop_music_fn: Callable[[int], None] | None = None,
        play_click_fn: Callable[[], float] | None = None,
    ) -> None:
        self.screen = screen
        self.hit_queue = hit_queue
        self.music_dir = music_dir
        self.renderer = renderer
        self.fps = fps
        self.play_music_fn = play_music_fn or self._default_play_music
        self.stop_music_fn = stop_music_fn or self._default_stop_music
        self._click_sound: pygame.mixer.Sound | None = None
        self.play_click_fn = play_click_fn or self._default_play_click

        self.keyboard = KeyboardInputHandler(enabled=start_in_keyboard_mode)
        self.ctx = GameContext(
            state=GameState.TITLE,
            available_charts=list(chart_paths),
            audio_offset=load_audio_offset(),
            keyboard_mode=start_in_keyboard_mode,
        )
        self.running = False
        self.finish_delay_sec: float = 1.5
        self._finish_at: float | None = None

    @staticmethod
    def _default_play_music(audio_path: Path) -> float:
        """播放音樂並立即回傳 time.monotonic() 作為 song_start。"""
        pygame.mixer.music.load(str(audio_path))
        pygame.mixer.music.play()
        return time.monotonic()

    @staticmethod
    def _default_stop_music(fadeout_ms: int = 0) -> None:
        """淡出或立即停止背景音樂；mixer 未初始化時安全略過。"""
        if pygame.mixer.get_init() is None:
            return
        if fadeout_ms > 0:
            pygame.mixer.music.fadeout(fadeout_ms)
        else:
            pygame.mixer.music.stop()

    def _default_play_click(self) -> float:
        """透過與音樂相同的 pygame.mixer 播放合成節拍器 click 並回傳實際播放時間；mixer 未初始化時安全略過並回傳當下時間。"""
        if pygame.mixer.get_init() is None:
            self._click_sound = None
            return time.monotonic()
        if self._click_sound is None:
            self._click_sound = build_metronome_click_sound()
        if self._click_sound is not None:
            self._click_sound.play()
        return time.monotonic()

    def _validate_selected_chart(self, chart_path: Path) -> bool:
        """進入校正前預先驗證譜面合法性與音檔是否存在；失敗時寫入 error_message。"""
        try:
            chart = load_chart(chart_path)
        except (ChartError, OSError) as exc:
            self.ctx.error_message = f"無法載入譜面 {chart_path}: {exc}"
            return False

        audio_path = self.music_dir / chart.audio
        if not audio_path.is_file():
            self.ctx.error_message = f"找不到音檔：{audio_path}"
            return False

        self.ctx.error_message = None
        return True

    def _drain_hit_events(
        self,
        pygame_events: list[pygame.event.Event],
        now: float,
    ) -> list[HitEvent]:
        """從跨行程 Queue 與鍵盤模擬器收集本幀所有的 HitEvent。"""
        events: list[HitEvent] = []
        if self.hit_queue is not None:
            while True:
                try:
                    events.append(self.hit_queue.get_nowait())
                except queue.Empty:
                    break
        events.extend(self.keyboard.process_pygame_events(pygame_events, now=now))
        self.ctx.keyboard_mode = self.keyboard.enabled
        return events

    def start_calibration(self, now: float, *, is_retry: bool = False) -> None:
        """停止殘留背景音樂、進入延遲校正狀態並啟動節拍器。"""
        self.stop_music_fn(0)
        session = CalibrationSession()
        session.start(now)
        self.ctx.calibration = session
        self.ctx.calibration_retry_needed = is_retry
        self.ctx.error_message = None
        self.ctx.state = GameState.CALIBRATION

    def start_song(self, chart_path: Path) -> bool:
        """載入譜面、播放音檔並切換進入遊玩狀態；載入或播放失敗時退回選歌並設定 error_message。"""
        self._finish_at = None
        try:
            chart: Chart = load_chart(chart_path)
        except (ChartError, OSError) as exc:
            self.ctx.timeline = None
            self.ctx.error_message = f"無法載入譜面 {chart_path}: {exc}"
            self.ctx.state = GameState.SONG_SELECT
            return False

        timeline = ChartTimeline(chart=chart, audio_offset=self.ctx.audio_offset)
        audio_path = self.music_dir / chart.audio
        try:
            song_start = self.play_music_fn(audio_path)
        except (pygame.error, FileNotFoundError, OSError) as exc:
            self.ctx.timeline = None
            self.ctx.error_message = f"無法播放音檔 {audio_path}: {exc}"
            self.ctx.state = GameState.SONG_SELECT
            return False

        timeline.start(song_start)
        self.ctx.timeline = timeline
        self.ctx.last_judgement = None
        self.ctx.error_message = None
        self.ctx.state = GameState.PLAYING
        return True

    def step(self, pygame_events: list[pygame.event.Event], now: float | None = None) -> None:
        """執行單幀邏輯更新（可傳入模擬時間與事件進行自動化測試）。"""
        current_time = now if now is not None else time.monotonic()

        for ev in pygame_events:
            if ev.type == pygame.QUIT:
                self.stop_music_fn(0)
                self.running = False
                return

        hit_events = self._drain_hit_events(pygame_events, current_time)
        if hit_events:
            # 即使 label 為 reject 也會更新 last_detection，讓偵測指示器即時顯示
            self.ctx.last_detection = hit_events[-1]

        if self.ctx.state == GameState.TITLE:
            for ev in pygame_events:
                if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self.ctx.state = GameState.SONG_SELECT
                    break

        elif self.ctx.state == GameState.SONG_SELECT:
            for ev in pygame_events:
                if ev.type != pygame.KEYDOWN:
                    continue
                if ev.key in (pygame.K_UP, pygame.K_LEFT) and self.ctx.available_charts:
                    self.ctx.selected_chart_index = (
                        self.ctx.selected_chart_index - 1
                    ) % len(self.ctx.available_charts)
                    self.ctx.error_message = None
                elif ev.key in (pygame.K_DOWN, pygame.K_RIGHT) and self.ctx.available_charts:
                    self.ctx.selected_chart_index = (
                        self.ctx.selected_chart_index + 1
                    ) % len(self.ctx.available_charts)
                    self.ctx.error_message = None
                elif ev.key in (pygame.K_RETURN, pygame.K_SPACE) and self.ctx.available_charts:
                    selected_path = self.ctx.available_charts[self.ctx.selected_chart_index]
                    if self._validate_selected_chart(selected_path):
                        # 每次選歌開始前固定進入延遲校正（DESIGN.md §2.5）
                        self.start_calibration(current_time)
                        break

        elif self.ctx.state == GameState.CALIBRATION:
            cal = self.ctx.calibration
            if cal is not None:
                if not cal.is_complete(current_time):
                    due_click_index = cal.consume_due_click(current_time)
                    if due_click_index is not None:
                        played_at = self.play_click_fn()
                        cal.mark_click_played(due_click_index, played_at)
                for hit in hit_events:
                    cal.record_hit(hit)
                if cal.is_complete(current_time):
                    offset = cal.compute_offset()
                    if offset is None:
                        # 有效拍數不足：不存檔、保留既有 audio_offset，重新開始一輪校正
                        self.start_calibration(current_time, is_retry=True)
                    else:
                        self.ctx.calibration_retry_needed = False
                        self.ctx.audio_offset = offset
                        save_audio_offset(offset)
                        selected_path = self.ctx.available_charts[self.ctx.selected_chart_index]
                        self.start_song(selected_path)

        elif self.ctx.state == GameState.PLAYING:
            tl = self.ctx.timeline
            if tl is not None:
                has_hit_judgement = False
                for hit in hit_events:
                    outcome = tl.handle_hit(hit)
                    # IGNORE（含 reject 與窗口外空打）不覆蓋上一次有效判定結果
                    if outcome.judgement != JudgementType.IGNORE:
                        self.ctx.last_judgement = outcome
                        has_hit_judgement = True
                misses = tl.update(current_time)
                # 同幀已有非 IGNORE 的打擊判定時，不讓 misses 蓋掉；沒有時才更新為最新的 MISS
                if misses and not has_hit_judgement:
                    self.ctx.last_judgement = misses[-1]
                if tl.judge_engine.is_finished:
                    # 全部音符判定完後停留一段時間顯示最後一個判定，時間到才淡出音樂進結算
                    if self._finish_at is None:
                        self._finish_at = current_time + self.finish_delay_sec
                    if current_time >= self._finish_at:
                        self.stop_music_fn(RESULT_MUSIC_FADEOUT_MS)
                        self.ctx.state = GameState.RESULT

        elif self.ctx.state == GameState.RESULT:
            for ev in pygame_events:
                if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self.ctx.state = GameState.SONG_SELECT
                    break

    def run(self) -> None:
        """啟動阻塞式 60fps 遊戲主迴圈。"""
        clock = pygame.time.Clock()
        self.running = True
        while self.running:
            events = pygame.event.get()
            self.step(events)
            if self.renderer is not None:
                self.renderer.render(self.screen, self.ctx)
                pygame.display.flip()
            clock.tick(self.fps)