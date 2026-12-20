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
from tempobeat.game.leaderboard import LeaderboardEntry, LeaderboardStore
from tempobeat.game.metrics import GameMetrics
from tempobeat.game.timeline import ChartTimeline
from tempobeat.shared.chart import Chart, ChartError, load_chart
from tempobeat.shared.events import HitEvent, SoundLabel

# 進入結算畫面時淡出背景音樂的毫秒數
RESULT_MUSIC_FADEOUT_MS: int = 1000

# 遊玩和校正畫面右上角的暫停按鈕，UI 也用這個位置繪製
PAUSE_BUTTON_RECT = pygame.Rect(1100, 24, 130, 46)


class GameState(str, Enum):
    TITLE = "TITLE"              # 標題畫面
    AUTH = "AUTH"                # 帳號登入 / 註冊畫面
    SONG_SELECT = "SONG_SELECT"  # 選歌畫面
    LEADERBOARD = "LEADERBOARD"  # 排行榜畫面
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
    mic_available: bool = True  # False：沒開麥克風，或音訊 process 出錯
    mic_on: bool = True         # 按 S 開關；關閉時忽略麥克風偵測到的打擊，鍵盤 F／J 不受影響
    last_detection: HitEvent | None = None    # 供判定線旁的偵測指示器顯示（含 reject）
    last_judgement: JudgeOutcome | None = None  # 供彈出判定文字與特效
    calibration: CalibrationSession | None = None
    calibration_retry_needed: bool = False  # 校正有效拍數不足而重試時為 True，供 UI 顯示「拍太少，請再試一次」
    timeline: ChartTimeline | None = None
    error_message: str | None = None        # 載入譜面或播放音檔失敗時的提示訊息，供 UI 顯示
    countdown_sec: float = 0.0
    paused: bool = False
    paused_at: float | None = None
    result_entered_at: float | None = None
    current_user: str | None = None
    auth_mode: str = "login"
    auth_username: str = ""
    auth_password: str = ""
    auth_focus: str = "username"
    auth_message: str = ""
    auth_message_ok: bool = False
    leaderboard_entries: list[LeaderboardEntry] = None  # type: ignore[assignment]
    leaderboard_title: str = ""
    last_rank: int | None = None

    def __post_init__(self) -> None:
        if self.available_charts is None:
            self.available_charts = []
        if self.leaderboard_entries is None:
            self.leaderboard_entries = []


STAR_POP_START_SEC: float = 0.45
STAR_POP_STEP_SEC: float = 0.40


def compute_result_stars(hit_rate: float) -> int:
    """依命中率分距計算結算星等（0～3 顆星）。"""
    if hit_rate >= 0.90:
        return 3
    if hit_rate >= 0.70:
        return 2
    if hit_rate >= 0.50:
        return 1
    return 0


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
        play_music_fn: Callable[[Path], float] | None = None,
        stop_music_fn: Callable[[int], None] | None = None,
        play_click_fn: Callable[[], float] | None = None,
        require_auth: bool = False,
        leaderboard_store: LeaderboardStore | None = None,
        on_score_recorded: Callable[[], None] | None = None,
        metrics: GameMetrics | None = None,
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
        self.require_auth = require_auth
        self.leaderboard_store = leaderboard_store or LeaderboardStore()
        self.on_score_recorded = on_score_recorded  # 在主迴圈裡呼叫，不能等待
        self.metrics = metrics or GameMetrics()
        self._leaderboard_return_state = GameState.SONG_SELECT
        self._chart_title_cache: dict[Path, str] = {}

        self.keyboard = KeyboardInputHandler()
        self.ctx = GameContext(
            state=GameState.TITLE,
            available_charts=list(chart_paths),
            audio_offset=load_audio_offset(),
            mic_available=hit_queue is not None,
            mic_on=hit_queue is not None,
        )
        self.running = False
        self.finish_delay_sec: float = 1.5
        self._finish_at: float | None = None
        self._result_entered_at: float | None = None
        self._pending_knock_at: float | None = None
        self.double_knock_window_sec: float = 0.42
        self._current_chart_path: Path | None = None
        self._result_sfx_cache: dict[bool, pygame.mixer.Sound | None] = {}
        self._star_sfx_cache: dict[int, pygame.mixer.Sound | None] = {}
        self._result_stars_earned: int = 0
        self._stars_sfx_played: int = 0
        self._refresh_leaderboard()

    def _get_selected_chart_title(self) -> str:
        if not self.ctx.available_charts:
            return ""
        path = self.ctx.available_charts[self.ctx.selected_chart_index]
        if path not in self._chart_title_cache:
            try:
                self._chart_title_cache[path] = load_chart(path).title
            except Exception:
                self._chart_title_cache[path] = path.stem
        return self._chart_title_cache[path]

    def _refresh_leaderboard(self, title: str | None = None) -> None:
        target_title = title if title is not None else self._get_selected_chart_title()
        self.ctx.leaderboard_title = target_title
        if target_title:
            self.ctx.leaderboard_entries = self.leaderboard_store.get_top_scores(target_title, limit=5)
        else:
            self.ctx.leaderboard_entries = []

    def _enter_auth(self) -> None:
        self.ctx.auth_message = ""
        self.ctx.auth_message_ok = False
        self.ctx.state = GameState.AUTH
        try:
            pygame.key.start_text_input()
        except Exception:
            pass

    def _leave_auth_to_song_select(self) -> None:
        try:
            pygame.key.stop_text_input()
        except Exception:
            pass
        self._refresh_leaderboard()
        self.ctx.state = GameState.SONG_SELECT

    def _submit_auth(self) -> None:
        if self.ctx.auth_mode == "register":
            ok, msg = self.leaderboard_store.register_user(
                self.ctx.auth_username, self.ctx.auth_password
            )
            self.ctx.auth_message = msg
            self.ctx.auth_message_ok = ok
            if ok:
                self.ctx.current_user = self.ctx.auth_username.strip()
                self.ctx.auth_password = ""
                self._leave_auth_to_song_select()
        else:
            ok, msg, display_name = self.leaderboard_store.login_user(
                self.ctx.auth_username, self.ctx.auth_password
            )
            self.ctx.auth_message = msg
            self.ctx.auth_message_ok = ok
            if ok and display_name is not None:
                self.ctx.current_user = display_name
                self.ctx.auth_password = ""
                self._leave_auth_to_song_select()

    @staticmethod
    def _build_result_sfx(passed: bool) -> pygame.mixer.Sound | None:
        """預先合成過關歡呼或失敗降調音效（無外部音檔依賴）。"""
        if pygame.mixer.get_init() is None:
            return None
        try:
            import numpy as np

            sr = 44100
            if passed:
                # 明亮上揚四音過關號角：C5 -> E5 -> G5 -> C6
                notes = [(523.25, 0.11), (659.25, 0.11), (783.99, 0.11), (1046.50, 0.30)]
                amp = 0.32
            else:
                # 逗趣下行失敗音效：E4 -> D#4 -> D4 -> C#4
                notes = [(329.63, 0.15), (311.13, 0.15), (293.66, 0.15), (277.18, 0.34)]
                amp = 0.30

            segments = []
            for freq, dur in notes:
                t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
                env = np.minimum(1.0, t / 0.012) * np.exp(-t / max(0.08, dur * 0.55))
                if passed:
                    tone = np.sin(2 * np.pi * freq * t) + 0.25 * np.sin(4 * np.pi * freq * t)
                else:
                    tone = np.sin(2 * np.pi * freq * t) + 0.30 * np.sin(6 * np.pi * freq * t)
                segments.append(amp * env * tone)

            mono = np.clip(np.concatenate(segments), -0.95, 0.95)
            pcm = (mono * 32767).astype(np.int16)
            return pygame.sndarray.make_sound(np.column_stack((pcm, pcm)))
        except Exception:
            return None

    def _play_result_sfx(self, passed: bool) -> None:
        if passed not in self._result_sfx_cache:
            self._result_sfx_cache[passed] = self._build_result_sfx(passed)
        snd = self._result_sfx_cache[passed]
        if snd is not None:
            try:
                snd.play()
            except pygame.error:
                pass

    @staticmethod
    def _build_star_sfx(star_index: int) -> pygame.mixer.Sound | None:
        """預先合成單顆星星跳出的清脆叮噹音效（依序升調）。"""
        if pygame.mixer.get_init() is None:
            return None
        try:
            import numpy as np

            freqs = (1046.50, 1318.51, 1567.98)  # C6, E6, G6
            freq = freqs[min(star_index, len(freqs) - 1)]
            sr = 44100
            dur = 0.22
            t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
            env = np.minimum(1.0, t / 0.008) * np.exp(-t / 0.08)
            wave = 0.34 * env * (np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t))
            pcm = (np.clip(wave, -0.95, 0.95) * 32767).astype(np.int16)
            return pygame.sndarray.make_sound(np.column_stack((pcm, pcm)))
        except Exception:
            return None

    def _play_star_sfx(self, star_index: int) -> None:
        if star_index not in self._star_sfx_cache:
            self._star_sfx_cache[star_index] = self._build_star_sfx(star_index)
        snd = self._star_sfx_cache[star_index]
        if snd is not None:
            try:
                snd.play()
            except pygame.error:
                pass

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

    def toggle_mic(self) -> None:
        """開關麥克風輸入。音訊 process 照常執行，重新打開時不必再等模型載入。"""
        if self.ctx.mic_available:
            self.ctx.mic_on = not self.ctx.mic_on

    def disable_mic(self) -> None:
        """麥克風故障時呼叫：關閉麥克風，而且按 S 也不能再打開。"""
        self.ctx.mic_available = False
        self.ctx.mic_on = False

    def _drain_hit_events(
        self,
        pygame_events: list[pygame.event.Event],
        now: float,
    ) -> list[HitEvent]:
        """收集本幀所有的 HitEvent：麥克風（打開時）加上鍵盤 F／J。"""
        # 登入畫面要打字，帳號或密碼裡的 S、F、J 只是文字
        typing = self.ctx.state == GameState.AUTH
        if not typing:
            for ev in pygame_events:
                if ev.type == pygame.KEYDOWN and ev.key == pygame.K_s:
                    self.toggle_mic()

        events: list[HitEvent] = []
        if self.hit_queue is not None:
            while True:
                try:
                    hit = self.hit_queue.get_nowait()
                except queue.Empty:
                    break
                # 關閉時也要清空 Queue，否則重新打開會一次冒出之前累積的打擊
                if self.ctx.mic_on:
                    events.append(hit)
                    self.metrics.observe_latency(hit.label, now - hit.t)
        if not typing:
            events.extend(self.keyboard.process_pygame_events(pygame_events, now=now))
        return events

    def start_calibration(self, now: float, *, is_retry: bool = False) -> None:
        """停止殘留背景音樂、進入延遲校正狀態並啟動節拍器。"""
        self.stop_music_fn(0)
        session = CalibrationSession()
        session.start(now)
        self.ctx.calibration = session
        self.ctx.calibration_retry_needed = is_retry
        self.ctx.paused = False
        self.ctx.paused_at = None
        self.ctx.error_message = None
        self.ctx.state = GameState.CALIBRATION

    def start_song(self, chart_path: Path) -> bool:
        """載入譜面、播放音檔並切換進入遊玩狀態；載入或播放失敗時退回選歌並設定 error_message。"""
        self._finish_at = None
        self.ctx.paused = False
        self.ctx.paused_at = None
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
        self._current_chart_path = chart_path
        self.ctx.timeline = timeline
        self.ctx.last_judgement = None
        self.ctx.error_message = None
        self.ctx.state = GameState.PLAYING
        return True

    def _confirm_selected_chart(self, now: float) -> None:
        """確認選歌：譜面與音檔都沒問題才進入延遲校正（DESIGN.md §2.5），否則留在選歌畫面。"""
        self._pending_knock_at = None
        selected_path = self.ctx.available_charts[self.ctx.selected_chart_index]
        if self._validate_selected_chart(selected_path):
            self.start_calibration(now)

    def pause_game(self, now: float) -> None:
        """暫停遊玩（含音樂）或延遲校正，凍結時間軸。"""
        if self.ctx.paused:
            return
        self.ctx.paused = True
        self.ctx.paused_at = now
        try:
            pygame.mixer.music.pause()
        except pygame.error:
            pass

    def resume_from_pause(self, now: float) -> None:
        """從暫停恢復並補償暫停期間的時間差。"""
        if not self.ctx.paused:
            return
        if self.ctx.paused_at is not None:
            pause_dur = max(0.0, now - self.ctx.paused_at)
            if self.ctx.state == GameState.CALIBRATION:
                if self.ctx.calibration is not None:
                    self.ctx.calibration.shift(pause_dur)
            else:
                if self.ctx.timeline is not None and self.ctx.timeline.song_start is not None:
                    self.ctx.timeline.song_start += pause_dur
                if self._finish_at is not None:
                    self._finish_at += pause_dur
        self.ctx.paused = False
        self.ctx.paused_at = None
        try:
            pygame.mixer.music.unpause()
        except pygame.error:
            pass

    def toggle_pause(self, now: float) -> None:
        if self.ctx.paused:
            self.resume_from_pause(now)
        else:
            self.pause_game(now)

    def _handle_pause_toggle(self, pygame_events: list[pygame.event.Event], now: float) -> bool:
        """遊玩和校正共用：按 P／Esc 或點右上角的按鈕時切換暫停，有切換就回傳 True。"""
        for ev in pygame_events:
            if (ev.type == pygame.KEYDOWN and ev.key in (pygame.K_ESCAPE, pygame.K_p)) or (
                ev.type == pygame.MOUSEBUTTONDOWN
                and ev.button == 1
                and PAUSE_BUTTON_RECT.collidepoint(ev.pos)
            ):
                self.toggle_pause(now)
                return True
        return False

    def _leave_pause_to(self, state: GameState) -> None:
        """從暫停畫面離開遊玩或校正。回到標題時登出（DESIGN.md §2.5）。"""
        self.stop_music_fn(0)
        self.ctx.paused = False
        self.ctx.paused_at = None
        self._pending_knock_at = None
        if state == GameState.TITLE:
            self.ctx.current_user = None
            self.ctx.auth_username = ""
            self.ctx.auth_password = ""
            self.ctx.auth_focus = "username"
        self.ctx.state = state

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
            go_next = False
            for hit in hit_events:
                if hit.label == SoundLabel.KNOCK:
                    if (
                        self._pending_knock_at is not None
                        and (hit.t - self._pending_knock_at) <= self.double_knock_window_sec
                    ):
                        self._pending_knock_at = None
                        go_next = True
                        break
                    self._pending_knock_at = hit.t
            if not go_next:
                for ev in pygame_events:
                    if ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                        self._pending_knock_at = None
                        go_next = True
                        break
            if go_next:
                if self.require_auth and self.ctx.current_user is None:
                    self._enter_auth()
                else:
                    self._refresh_leaderboard()
                    self.ctx.state = GameState.SONG_SELECT

        elif self.ctx.state == GameState.AUTH:
            for ev in pygame_events:
                if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                    if pygame.Rect(430, 178, 200, 44).collidepoint(ev.pos):
                        self.ctx.auth_mode = "login"
                        self.ctx.auth_message = ""
                    elif pygame.Rect(650, 178, 200, 44).collidepoint(ev.pos):
                        self.ctx.auth_mode = "register"
                        self.ctx.auth_message = ""
                    elif pygame.Rect(430, 268, 420, 48).collidepoint(ev.pos):
                        self.ctx.auth_focus = "username"
                    elif pygame.Rect(430, 358, 420, 48).collidepoint(ev.pos):
                        self.ctx.auth_focus = "password"
                    elif pygame.Rect(430, 444, 240, 50).collidepoint(ev.pos):
                        self._submit_auth()
                        return
                    elif pygame.Rect(690, 444, 160, 50).collidepoint(ev.pos):
                        self.ctx.current_user = None
                        self.ctx.auth_password = ""
                        self._leave_auth_to_song_select()
                        return
                elif ev.type == pygame.TEXTINPUT:
                    txt = ev.text
                    if txt and txt.isprintable():
                        if self.ctx.auth_focus == "username" and len(self.ctx.auth_username) < 16:
                            self.ctx.auth_username += txt
                        elif self.ctx.auth_focus == "password" and len(self.ctx.auth_password) < 24:
                            self.ctx.auth_password += txt
                elif ev.type == pygame.KEYDOWN:
                    if ev.key == pygame.K_TAB:
                        if getattr(ev, "mod", 0) & pygame.KMOD_SHIFT:
                            self.ctx.auth_mode = "register" if self.ctx.auth_mode == "login" else "login"
                            self.ctx.auth_message = ""
                        else:
                            self.ctx.auth_focus = "password" if self.ctx.auth_focus == "username" else "username"
                    elif ev.key == pygame.K_F1:
                        self.ctx.auth_mode = "register" if self.ctx.auth_mode == "login" else "login"
                        self.ctx.auth_message = ""
                    elif ev.key in (pygame.K_UP, pygame.K_DOWN):
                        self.ctx.auth_focus = "password" if self.ctx.auth_focus == "username" else "username"
                    elif ev.key == pygame.K_BACKSPACE:
                        if self.ctx.auth_focus == "username":
                            self.ctx.auth_username = self.ctx.auth_username[:-1]
                        else:
                            self.ctx.auth_password = self.ctx.auth_password[:-1]
                    elif ev.key == pygame.K_RETURN:
                        if self.ctx.auth_focus == "username" and not self.ctx.auth_password:
                            self.ctx.auth_focus = "password"
                        else:
                            self._submit_auth()
                            return
                    elif ev.key == pygame.K_ESCAPE:
                        self.ctx.current_user = None
                        self.ctx.auth_password = ""
                        self._leave_auth_to_song_select()
                        return

        elif self.ctx.state == GameState.SONG_SELECT:
            prev_idx = self.ctx.selected_chart_index
            confirmed = False
            for ev in pygame_events:
                if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                    if pygame.Rect(940, 28, 155, 42).collidepoint(ev.pos):
                        self._pending_knock_at = None
                        self._leaderboard_return_state = GameState.SONG_SELECT
                        self._refresh_leaderboard()
                        self.ctx.state = GameState.LEADERBOARD
                        return
                    if pygame.Rect(740, 28, 188, 42).collidepoint(ev.pos):
                        self._pending_knock_at = None
                        self._enter_auth()
                        return
                elif ev.type == pygame.KEYDOWN:
                    if ev.key == pygame.K_l:
                        self._pending_knock_at = None
                        self._leaderboard_return_state = GameState.SONG_SELECT
                        self._refresh_leaderboard()
                        self.ctx.state = GameState.LEADERBOARD
                        return
                    if ev.key == pygame.K_a:
                        self._pending_knock_at = None
                        self._enter_auth()
                        return

            if self.ctx.available_charts:
                for hit in hit_events:
                    if hit.label == SoundLabel.CLAP:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index + 1
                        ) % len(self.ctx.available_charts)
                        self.ctx.error_message = None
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
                    self.ctx.error_message = None

            if confirmed:
                self._confirm_selected_chart(current_time)
            else:
                for ev in pygame_events:
                    if ev.type != pygame.KEYDOWN:
                        continue
                    if ev.key in (pygame.K_UP, pygame.K_LEFT) and self.ctx.available_charts:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index - 1
                        ) % len(self.ctx.available_charts)
                        self.ctx.error_message = None
                    elif ev.key in (pygame.K_DOWN, pygame.K_RIGHT) and self.ctx.available_charts:
                        self._pending_knock_at = None
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index + 1
                        ) % len(self.ctx.available_charts)
                        self.ctx.error_message = None
                    elif ev.key in (pygame.K_RETURN, pygame.K_SPACE) and self.ctx.available_charts:
                        self._confirm_selected_chart(current_time)
                        break

            if self.ctx.selected_chart_index != prev_idx:
                self._refresh_leaderboard()

        elif self.ctx.state == GameState.LEADERBOARD:
            prev_idx = self.ctx.selected_chart_index
            for hit in hit_events:
                if hit.label == SoundLabel.CLAP and self.ctx.available_charts:
                    self.ctx.selected_chart_index = (
                        self.ctx.selected_chart_index + 1
                    ) % len(self.ctx.available_charts)
                elif hit.label == SoundLabel.KNOCK and self.ctx.available_charts:
                    self.ctx.selected_chart_index = (
                        self.ctx.selected_chart_index - 1
                    ) % len(self.ctx.available_charts)
            for ev in pygame_events:
                if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
                    if pygame.Rect(540, 588, 200, 46).collidepoint(ev.pos):
                        self.ctx.state = self._leaderboard_return_state
                        return
                elif ev.type == pygame.KEYDOWN:
                    if ev.key in (pygame.K_UP, pygame.K_LEFT) and self.ctx.available_charts:
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index - 1
                        ) % len(self.ctx.available_charts)
                    elif ev.key in (pygame.K_DOWN, pygame.K_RIGHT) and self.ctx.available_charts:
                        self.ctx.selected_chart_index = (
                            self.ctx.selected_chart_index + 1
                        ) % len(self.ctx.available_charts)
                    elif ev.key in (pygame.K_ESCAPE, pygame.K_l, pygame.K_RETURN, pygame.K_SPACE):
                        self.ctx.state = self._leaderboard_return_state
                        return
            if self.ctx.selected_chart_index != prev_idx:
                self._refresh_leaderboard()

        elif self.ctx.state == GameState.CALIBRATION:
            if self._handle_pause_toggle(pygame_events, current_time):
                return

            if self.ctx.paused:
                for ev in pygame_events:
                    if ev.type == pygame.KEYDOWN:
                        if ev.key == pygame.K_r:
                            self.start_calibration(current_time)
                            return
                        if ev.key in (pygame.K_q, pygame.K_RETURN, pygame.K_SPACE):
                            self._leave_pause_to(GameState.SONG_SELECT)
                            return
                        if ev.key == pygame.K_m:
                            self._leave_pause_to(GameState.TITLE)
                            return
                return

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
            if self._handle_pause_toggle(pygame_events, current_time):
                return

            if self.ctx.paused:
                for ev in pygame_events:
                    if ev.type == pygame.KEYDOWN:
                        if ev.key == pygame.K_r and self._current_chart_path is not None:
                            self.stop_music_fn(0)
                            self.start_song(self._current_chart_path)
                            return
                        if ev.key in (pygame.K_q, pygame.K_RETURN, pygame.K_SPACE):
                            self._leave_pause_to(GameState.SONG_SELECT)
                            return
                return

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
                        self._pending_knock_at = None
                        self._result_entered_at = current_time
                        self.ctx.result_entered_at = current_time
                        tr = tl.judge_engine.tracker
                        total_judged = tr.perfect_count + tr.good_count + tr.wrong_count + tr.miss_count
                        hit_rate = (tr.perfect_count + tr.good_count) / max(1, total_judged)
                        self._result_stars_earned = compute_result_stars(hit_rate)
                        self._stars_sfx_played = 0
                        if self.ctx.current_user is not None:
                            self.ctx.last_rank = self.leaderboard_store.record_score(
                                username=self.ctx.current_user,
                                chart_title=tl.chart.title,
                                score=tr.score,
                                hit_rate=hit_rate,
                                stars=self._result_stars_earned,
                                max_combo=tr.max_combo,
                            )
                            if self.on_score_recorded is not None:
                                self.on_score_recorded()
                        else:
                            self.ctx.last_rank = None
                        self._refresh_leaderboard(tl.chart.title)
                        self._play_result_sfx(hit_rate >= 0.50)
                        self.ctx.state = GameState.RESULT

        elif self.ctx.state == GameState.RESULT:
            if self._result_entered_at is not None:
                elapsed = current_time - self._result_entered_at
                while (
                    self._stars_sfx_played < self._result_stars_earned
                    and elapsed >= STAR_POP_START_SEC + self._stars_sfx_played * STAR_POP_STEP_SEC
                ):
                    self._play_star_sfx(self._stars_sfx_played)
                    self._stars_sfx_played += 1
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
                if ev.type == pygame.KEYDOWN:
                    if ev.key == pygame.K_l:
                        self._pending_knock_at = None
                        self._leaderboard_return_state = GameState.RESULT
                        if self.ctx.timeline is not None:
                            self._refresh_leaderboard(self.ctx.timeline.chart.title)
                        self.ctx.state = GameState.LEADERBOARD
                        return
                    if ev.key in (pygame.K_RETURN, pygame.K_SPACE):
                        self._pending_knock_at = None
                        self._refresh_leaderboard()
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
            self.metrics.count_frame()
