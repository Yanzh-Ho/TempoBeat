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
    load_audio_offset,
    save_audio_offset,
)
from tempobeat.game.judge import JudgeOutcome
from tempobeat.game.keyboard_input import KeyboardInputHandler
from tempobeat.game.timeline import ChartTimeline
from tempobeat.shared.chart import Chart, load_chart
from tempobeat.shared.events import HitEvent, SoundLabel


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
    timeline: ChartTimeline | None = None
    countdown_sec: float = 0.0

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
    ) -> None:
        self.screen = screen
        self.hit_queue = hit_queue
        self.music_dir = music_dir
        self.renderer = renderer
        self.fps = fps
        self.play_music_fn = play_music_fn or self._default_play_music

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
        self._result_entered_at: float | None = None
        self._pending_knock_at: float | None = None
        self.double_knock_window_sec: float = 0.42

    @staticmethod
    def _default_play_music(audio_path: Path) -> float:
        """播放音樂並立即回傳 time.monotonic() 作為 song_start。"""
        pygame.mixer.music.load(str(audio_path))
        pygame.mixer.music.play()
        return time.monotonic()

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

    def start_calibration(self, now: float) -> None:
        """進入延遲校正狀態並啟動節拍器。"""
        session = CalibrationSession()
        session.start(now)
        self.ctx.calibration = session
        self.ctx.state = GameState.CALIBRATION

    def start_song(self, chart_path: Path) -> None:
        """載入譜面、播放音檔並切換進入遊玩狀態。"""
        chart: Chart = load_chart(chart_path)
        timeline = ChartTimeline(chart=chart, audio_offset=self.ctx.audio_offset)
        audio_path = self.music_dir / chart.audio
        song_start = self.play_music_fn(audio_path)
        timeline.start(song_start)
        self.ctx.timeline = timeline
        self.ctx.last_judgement = None
        self._finish_at = None
        self.ctx.state = GameState.PLAYING

    def step(self, pygame_events: list[pygame.event.Event], now: float | None = None) -> None:
        """執行單幀邏輯更新（可傳入模擬時間與事件進行自動化測試）。"""
        current_time = now if now is not None else time.monotonic()

        for ev in pygame_events:
            if ev.type == pygame.QUIT:
                self.running = False
                return

        hit_events = self._drain_hit_events(pygame_events, current_time)
        if hit_events:
            # 即使 label 為 reject 也會更新 last_detection，讓偵測指示器即時顯示
            self.ctx.last_detection = hit_events[-1]

        if self.ctx.state == GameState.TITLE:
            for hit in hit_events:
                if hit.label == SoundLabel.KNOCK:
                    if (
                        self._pending_knock_at is not None
                        and (hit.t - self._pending_knock_at) <= self.double_knock_window_sec
                    ):
                        self._pending_knock_at = None
                        self.ctx.state = GameState.SONG_SELECT
                        return
                    self._pending_knock_at = hit.t
            for ev in pygame_events:
                if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self._pending_knock_at = None
                    self.ctx.state = GameState.SONG_SELECT

        elif self.ctx.state == GameState.SONG_SELECT:
            confirmed = False
            if self.ctx.available_charts:
                for hit in hit_events:
                    if hit.label == SoundLabel.CLAP:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index + 1
                        ) % len(self.ctx.available_charts)
                    elif hit.label == SoundLabel.KNOCK:
                        if (
                            self._pending_knock_at is not None
                            and (hit.t - self._pending_knock_at) <= self.double_knock_window_sec
                        ):
                            self._pending_knock_at = None
                            confirmed = True
                            break
                        self._pending_knock_at = hit.t

                if (
                    not confirmed
                    and self._pending_knock_at is not None
                    and (current_time - self._pending_knock_at) >= self.double_knock_window_sec
                ):
                    self._pending_knock_at = None
                    self.ctx.selected_chart_index = (
                        self.ctx.selected_chart_index - 1
                    ) % len(self.ctx.available_charts)

            if confirmed:
                self.start_calibration(current_time)
            else:
                for ev in pygame_events:
                    if ev.type != pygame.KEYDOWN:
                        continue
                    if ev.key in (pygame.K_UP, pygame.K_LEFT) and self.ctx.available_charts:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index - 1
                        ) % len(self.ctx.available_charts)
                    elif ev.key in (pygame.K_DOWN, pygame.K_RIGHT) and self.ctx.available_charts:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index + 1
                        ) % len(self.ctx.available_charts)
                    elif ev.key in (pygame.K_RETURN, pygame.K_SPACE) and self.ctx.available_charts:
                        self._pending_knock_at = None
                        # 每次選歌開始前固定進入延遲校正（DESIGN.md §2.5）
                        self.start_calibration(current_time)

        elif self.ctx.state == GameState.CALIBRATION:
            cal = self.ctx.calibration
            if cal is not None:
                for hit in hit_events:
                    cal.record_hit(hit)
                if cal.is_complete(current_time):
                    offset = cal.compute_offset()
                    self.ctx.audio_offset = offset
                    save_audio_offset(offset)
                    selected_path = self.ctx.available_charts[self.ctx.selected_chart_index]
                    self.start_song(selected_path)

        elif self.ctx.state == GameState.PLAYING:
            tl = self.ctx.timeline
            if tl is not None:
                for hit in hit_events:
                    outcome = tl.handle_hit(hit)
                    self.ctx.last_judgement = outcome
                misses = tl.update(current_time)
                if misses:
                    self.ctx.last_judgement = misses[-1]
                if tl.judge_engine.is_finished:
                    if self._finish_at is None:
                        self._finish_at = current_time + self.finish_delay_sec
                    if current_time >= self._finish_at:
                        try:
                            pygame.mixer.music.stop()
                        except pygame.error:
                            pass
                        self._pending_knock_at = None
                        self._result_entered_at = current_time
                        self.ctx.state = GameState.RESULT

        elif self.ctx.state == GameState.RESULT:
            can_leave = (
                self._result_entered_at is None
                or (current_time - self._result_entered_at) >= 1.0
            )
            if not can_leave:
                return
            for hit in hit_events:
                if hit.label == SoundLabel.KNOCK:
                    if (
                        self._pending_knock_at is not None
                        and (hit.t - self._pending_knock_at) <= self.double_knock_window_sec
                    ):
                        self._pending_knock_at = None
                        self.ctx.state = GameState.SONG_SELECT
                        return
                    self._pending_knock_at = hit.t
            for ev in pygame_events:
                if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                    self._pending_knock_at = None
                    self.ctx.state = GameState.SONG_SELECT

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