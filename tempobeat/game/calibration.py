"""Latency calibration logic for TempoBeat (DESIGN.md §2.5).
每次開局前執行約 15 秒（4 拍預備拍 + 16 拍校正拍），取 (打擊時間 - 拍點時間) 的
中位數作為 audio_offset，並存入使用者家目錄設定檔（不污染 Git 倉庫）。
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

import numpy as np
import pygame

from tempobeat.shared.events import HitEvent, SoundLabel

# 存放在本機使用者目錄下，避免產生未追蹤檔案污染 Git 專案目錄
DEFAULT_CALIBRATION_PATH = Path.home() / ".tempobeat" / "calibration.json"

# 校正至少需要收集到的有效拍點命中數，不足時不覆蓋舊 offset 並要求重試
MIN_CALIBRATION_HITS: int = 8

# 吸收浮點數累積誤差（1 奈秒），避免節拍器 click 延遲一幀才觸發
CLICK_EPSILON: float = 1e-9


def build_metronome_click_sound(
    freq_hz: float = 1500.0,
    duration_sec: float = 0.025,
    volume: float = 0.5,
) -> pygame.mixer.Sound | None:
    """以 numpy 合成短促節拍器 click 並透過 pygame.sndarray.make_sound 建立 Sound。

    暫定實作：節拍器音色待與角色 D 討論（不從 assets/ 載入檔案）。
    與音樂共用同一個 pygame.mixer 輸出；若 mixer 尚未初始化則安全回傳 None。
    """
    mixer_init = pygame.mixer.get_init()
    if mixer_init is None:
        return None

    sample_rate, fmt, channels = mixer_init
    n_samples = max(1, int(round(sample_rate * duration_sec)))
    t = np.arange(n_samples, dtype=np.float64) / sample_rate
    # 快速指數衰減包絡，產生短促清脆的 click
    envelope = np.exp(-t / (duration_sec / 5.0))
    wave = np.sin(2.0 * np.pi * freq_hz * t) * envelope * volume

    if fmt == -16:
        mono = np.clip(wave * 32767.0, -32768.0, 32767.0).astype(np.int16)
    elif fmt == 16:
        mono = np.clip((wave * 0.5 + 0.5) * 65535.0, 0.0, 65535.0).astype(np.uint16)
    elif fmt == -8:
        mono = np.clip(wave * 127.0, -128.0, 127.0).astype(np.int8)
    elif fmt == 8:
        mono = np.clip((wave * 0.5 + 0.5) * 255.0, 0.0, 255.0).astype(np.uint8)
    elif fmt == 32:
        mono = np.clip(wave, -1.0, 1.0).astype(np.float32)
    else:
        mono = np.clip(wave * 32767.0, -32768.0, 32767.0).astype(np.int16)

    if channels <= 1:
        samples = mono
    else:
        samples = np.ascontiguousarray(np.column_stack([mono] * channels))

    return pygame.sndarray.make_sound(samples)


class CalibrationSession:
    """管理單次延遲校正流程的節拍時間點與打擊誤差收集。"""

    def __init__(
        self,
        bpm: float = 80.0,
        total_beats: int = 16,
        warmup_beats: int = 4,
        max_match_window: float = 0.35,
        min_hits: int = MIN_CALIBRATION_HITS,
    ) -> None:
        self.bpm: float = bpm
        self.beat_interval: float = 60.0 / bpm
        self.total_beats: int = total_beats
        self.warmup_beats: int = warmup_beats
        self.max_match_window: float = max_match_window
        self.min_hits: int = min_hits

        self.start_time: float | None = None
        self.click_times: list[float] = []
        self.beat_times: list[float] = []
        self.actual_click_times: dict[int, float] = {}
        self.recorded_deltas: list[float] = []
        self._matched_beats: set[int] = set()
        self._next_click_index: int = 0

    def start(self, now: float) -> None:
        """啟動校正節拍器，計算所有節拍點（含預備拍）與正式 16 拍的 monotonic 時間戳。"""
        self.start_time = now
        self.click_times = [
            now + i * self.beat_interval
            for i in range(self.warmup_beats + self.total_beats)
        ]
        self.beat_times = self.click_times[self.warmup_beats:]
        self.actual_click_times.clear()
        self.recorded_deltas.clear()
        self._matched_beats.clear()
        self._next_click_index = 0

    def shift(self, delta_sec: float) -> None:
        """暫停後恢復時，把還沒播放的拍點往後移 delta_sec 秒。

        actual_click_times 是已經播出的 click 的真實時間，不能跟著移。
        """
        if self.start_time is None:
            return
        self.start_time += delta_sec
        self.click_times = [t + delta_sec for t in self.click_times]
        self.beat_times = self.click_times[self.warmup_beats:]

    def consume_due_click(self, now: float) -> int | None:
        """檢查是否有尚未播放的節拍器拍點（含預備拍）已到達，回傳該拍在 click_times 的索引。

        若同一幀補到多拍，僅回傳最後一個已到達的拍點索引（呼叫端只播一次、只記錄該拍實際時間）。
        """
        if not self.click_times:
            return None
        due_index: int | None = None
        while (
            self._next_click_index < len(self.click_times)
            and now >= self.click_times[self._next_click_index] - CLICK_EPSILON
        ):
            due_index = self._next_click_index
            self._next_click_index += 1
        return due_index

    def mark_click_played(self, click_index: int, played_at: float) -> None:
        """記錄指定節拍器拍點（含預備拍索引）實際播出 click 的 monotonic 時間。"""
        if 0 <= click_index < len(self.click_times):
            self.actual_click_times[click_index] = played_at

    def get_beat_time(self, beat_index: int) -> float:
        """回傳第 beat_index 個正式拍的參考時間（已記錄實際播放時間則用之，否則用排定時間）。"""
        click_index = self.warmup_beats + beat_index
        if click_index in self.actual_click_times:
            return self.actual_click_times[click_index]
        return self.beat_times[beat_index]

    def get_current_beat_index(self, now: float) -> int:
        """回傳目前進行到第幾拍（負數代表預備拍期間，供 UI 顯示倒數提示）。"""
        if self.start_time is None:
            return -self.warmup_beats
        elapsed = now - self.start_time
        return int(elapsed // self.beat_interval) - self.warmup_beats

    def is_complete(self, now: float) -> bool:
        """所有校正拍點與容許窗口皆已結束時回傳 True。"""
        if not self.beat_times:
            return False
        return now > self.beat_times[-1] + self.max_match_window

    def record_hit(self, event: HitEvent) -> float | None:
        """將打擊時間配對到最接近的校正拍點，並記錄時間差（秒）。"""
        if event.label == SoundLabel.REJECT or not self.beat_times:
            return None

        best_idx: int | None = None
        best_abs_diff = float("inf")
        best_diff = 0.0

        for idx in range(len(self.beat_times)):
            if idx in self._matched_beats:
                continue
            beat_t = self.get_beat_time(idx)
            diff = event.t - beat_t
            abs_diff = abs(diff)
            if abs_diff <= self.max_match_window and abs_diff < best_abs_diff:
                best_abs_diff = abs_diff
                best_diff = diff
                best_idx = idx

        if best_idx is None:
            return None

        self._matched_beats.add(best_idx)
        self.recorded_deltas.append(best_diff)
        return best_diff

    @property
    def has_enough_hits(self) -> bool:
        """是否已收集到足夠的有效校正命中數。"""
        return len(self.recorded_deltas) >= self.min_hits

    def compute_offset(self) -> float | None:
        """計算所有記錄偏差的中位數（能有效排除單次誤觸離群值）。

        若有效命中數少於 min_hits（預設 MIN_CALIBRATION_HITS），回傳 None 表示本次校正無效。
        """
        if not self.has_enough_hits:
            return None
        return float(statistics.median(self.recorded_deltas))


def save_audio_offset(
    offset_sec: float,
    path: str | Path = DEFAULT_CALIBRATION_PATH,
) -> None:
    """將校正後的 audio_offset（秒）寫入本機 JSON 設定檔。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"audio_offset": offset_sec}, indent=2),
        encoding="utf-8",
    )


def load_audio_offset(path: str | Path = DEFAULT_CALIBRATION_PATH) -> float:
    """讀取本機儲存的 audio_offset；若檔案不存在或損毀則安全回傳 0.0。"""
    target = Path(path)
    if not target.exists():
        return 0.0
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return float(data.get("audio_offset", 0.0))
    except (ValueError, TypeError, json.JSONDecodeError):
        return 0.0