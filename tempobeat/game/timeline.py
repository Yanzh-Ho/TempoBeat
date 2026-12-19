"""Chart timeline management for TempoBeat.
負責維護歌曲單調時間軸（monotonic clock）、推進判定狀態，並提供 UI 渲染可見音符。
"""

from __future__ import annotations

from dataclasses import dataclass

from tempobeat.game.judge import JudgeEngine, JudgeOutcome
from tempobeat.shared.chart import Chart, Note
from tempobeat.shared.events import HitEvent


@dataclass(frozen=True)
class VisibleNote:
    """提供給 UI 繪製軌道音符的資料結構。"""

    index: int
    note: Note
    time_until_hit: float  # 距離判定線還剩幾秒（note.time - get_song_time(now)，已扣除 audio_offset）
    judged: bool


class ChartTimeline:
    """管理單首歌曲的播放時間基準與判定進度。"""

    def __init__(self, chart: Chart, audio_offset: float = 0.0) -> None:
        self.chart: Chart = chart
        self.audio_offset: float = audio_offset
        self.song_start: float | None = None
        self.judge_engine = JudgeEngine(chart.notes)

    def start(self, now: float) -> None:
        """記錄呼叫 pygame.mixer.music.play() 當下的 monotonic 時間戳。"""
        self.song_start = now

    def get_song_time(self, now: float) -> float:
        """計算已扣除 audio_offset 的歌曲時間（秒），使畫面與判定使用相同時間座標（絕不使用 get_pos()）。"""
        if self.song_start is None:
            return 0.0
        return now - self.song_start - self.audio_offset

    def handle_hit(self, event: HitEvent) -> JudgeOutcome:
        """將打擊事件交給 JudgeEngine 進行判定。"""
        if self.song_start is None:
            raise RuntimeError("Timeline has not been started yet.")
        return self.judge_engine.judge_hit(
            event=event,
            song_start=self.song_start,
            audio_offset=self.audio_offset,
        )

    def update(self, now: float) -> list[JudgeOutcome]:
        """每幀推進時間軸並結算超時漏掉的 MISS 音符。

        get_song_time() 已扣除 audio_offset，呼叫 update_misses() 時不再重複傳入 audio_offset。
        """
        if self.song_start is None:
            return []
        song_time = self.get_song_time(now)
        return self.judge_engine.update_misses(song_time)

    def get_visible_notes(
        self,
        now: float,
        lookahead_sec: float = 2.5,
        past_sec: float = 0.25,
    ) -> list[VisibleNote]:
        """篩選出目前在畫面可視時間範圍內、且尚未被擊中的音符（與判定共用扣除 audio_offset 後的時間軸）。"""
        song_time = self.get_song_time(now)
        visible: list[VisibleNote] = []
        for idx, note in enumerate(self.chart.notes):
            time_until_hit = note.time - song_time
            if time_until_hit < -past_sec:
                continue
            if time_until_hit > lookahead_sec:
                # 因為 chart.notes 已依時間排序，超過預讀時間即可提早結束迴圈
                break
            judged = self.judge_engine.judged[idx]
            if not judged:
                visible.append(
                    VisibleNote(
                        index=idx,
                        note=note,
                        time_until_hit=time_until_hit,
                        judged=judged,
                    )
                )
        return visible