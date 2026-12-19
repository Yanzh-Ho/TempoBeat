"""Standalone keyboard-mode preview runner for the TempoBeat UI."""

from __future__ import annotations

from pathlib import Path

import pygame

from tempobeat.game.loop import GameLoop, GameState
from tempobeat.ui.renderer import TempoBeatRenderer
from tempobeat.ui.theme import SCREEN_HEIGHT, SCREEN_WIDTH


class PreviewGameLoop(GameLoop):
    """UI 預覽用主迴圈：選歌後跳過 15 秒校正，改以 3 秒預備倒數進入遊玩。"""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.ctx.audio_offset = 0.0
        self._pending_play_at: float | None = None
        self._pending_audio: Path | None = None
        self._last_countdown_beep: int | None = None
        self._beep_sound = self._build_beep_sound()

    @staticmethod
    def _build_beep_sound() -> pygame.mixer.Sound | None:
        if pygame.mixer.get_init() is None:
            return None
        try:
            import numpy as np

            sr = 44100
            dur = 0.09
            t = np.linspace(0, dur, int(sr * dur), endpoint=False)
            env = np.minimum(1.0, t / 0.006) * np.exp(-t / 0.035)
            wave = (0.35 * env * np.sin(2 * np.pi * 880.0 * t) * 32767).astype(np.int16)
            stereo = np.column_stack((wave, wave))
            return pygame.sndarray.make_sound(stereo)
        except Exception:
            return None

    def _validate_selected_chart(self, chart_path: Path) -> bool:
        """預覽允許缺少音檔（無聲遊玩），所以不檢查音檔是否存在。"""
        return True

    def start_calibration(self, now: float, *, is_retry: bool = False) -> None:
        selected_path = self.ctx.available_charts[self.ctx.selected_chart_index]
        self.start_song(selected_path)

    def start_song(self, chart_path: Path) -> bool:
        import time
        from tempobeat.game.timeline import ChartTimeline
        from tempobeat.shared.chart import load_chart

        chart = load_chart(chart_path)
        timeline = ChartTimeline(chart=chart, audio_offset=self.ctx.audio_offset)
        now = time.monotonic()
        lead_in = 3.0
        timeline.start(now + lead_in)

        audio_path = self.music_dir / chart.audio
        target = audio_path
        if not target.exists() and target.with_suffix(".mp3").exists():
            target = target.with_suffix(".mp3")
        if target.exists():
            try:
                pygame.mixer.music.load(str(target))
            except pygame.error:
                pass

        self._current_chart_path = chart_path
        self._pending_audio = target
        self._pending_play_at = now + lead_in
        self._last_countdown_beep = None
        self.ctx.countdown_sec = lead_in
        self.ctx.timeline = timeline
        self.ctx.last_judgement = None
        self.ctx.paused = False
        self.ctx.paused_at = None
        self._finish_at = None
        self.ctx.state = GameState.PLAYING
        return True

    def resume_from_pause(self, now: float) -> None:
        if self.ctx.paused and self.ctx.paused_at is not None and self._pending_play_at is not None:
            self._pending_play_at += max(0.0, now - self.ctx.paused_at)
        super().resume_from_pause(now)

    def step(self, pygame_events: list[pygame.event.Event], now: float | None = None) -> None:
        import time

        current_time = now if now is not None else time.monotonic()
        if (
            not self.ctx.paused
            and self.ctx.state == GameState.PLAYING
            and self._pending_play_at is not None
        ):
            import math

            rem = self._pending_play_at - current_time
            if rem > 0:
                self.ctx.countdown_sec = rem
                cd_num = int(math.ceil(rem))
                if cd_num != self._last_countdown_beep:
                    self._last_countdown_beep = cd_num
                    if self._beep_sound is not None:
                        self._beep_sound.play()
            else:
                self.ctx.countdown_sec = 0.0
                self._pending_play_at = None
                if self._pending_audio is not None and self._pending_audio.exists():
                    try:
                        pygame.mixer.music.play()
                    except pygame.error:
                        pass
                if self.ctx.timeline is not None:
                    self.ctx.timeline.start(current_time)
        super().step(pygame_events, now=now)


def main() -> None:
    pygame.mixer.pre_init(44100, -16, 2, 512)
    pygame.init()
    pygame.key.stop_text_input()
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
    pygame.display.set_caption("TempoBeat — UI Preview (720p)")

    root = Path(__file__).resolve().parents[2]
    charts_dir = root / "charts"
    ordered_names = ["happy_birthday.json", "attention.json", "apt.json", "inmu_king.json"]
    chart_paths = []
    for name in ordered_names:
        p = charts_dir / name
        if p.exists():
            chart_paths.append(p)
        elif name == "happy_birthday.json":
            fixture = root / "tests" / "fixtures" / "example_chart.json"
            if fixture.exists():
                chart_paths.append(fixture)
    if charts_dir.exists():
        for p in sorted(charts_dir.glob("*.json")):
            if p not in chart_paths:
                chart_paths.append(p)

    def _silent_play(_audio_path: Path) -> float:
        import time

        target = _audio_path
        if not target.exists() and target.with_suffix(".mp3").exists():
            target = target.with_suffix(".mp3")
        if target.exists():
            try:
                pygame.mixer.music.load(str(target))
                pygame.mixer.music.play()
            except pygame.error:
                pass
        return time.monotonic()

    renderer = TempoBeatRenderer()
    loop = PreviewGameLoop(
        screen=screen,
        hit_queue=None,
        chart_paths=chart_paths,
        music_dir=root / "assets" / "music",
        renderer=renderer,
        start_in_keyboard_mode=True,
        play_music_fn=_silent_play,
        require_auth=True,
    )
    loop.run()
    pygame.quit()


if __name__ == "__main__":
    main()
