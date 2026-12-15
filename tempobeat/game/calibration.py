"""Latency calibration logic for TempoBeat (DESIGN.md §2.5).
每次開局前執行約 15 秒（4 拍預備拍 + 16 拍校正拍），取 (打擊時間 - 拍點時間) 的
中位數作為 audio_offset，並存入使用者家目錄設定檔（不污染 Git 倉庫）。
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from tempobeat.shared.events import HitEvent, SoundLabel

# 存放在本機使用者目錄下，避免產生未追蹤檔案污染 Git 專案目錄
DEFAULT_CALIBRATION_PATH = Path.home() / ".tempobeat" / "calibration.json"

class CalibrationSession:
    """管理單次延遲校正流程的節拍時間點與打擊誤差收集。"""

    def __init__(
        self,
        bpm: float = 80.0,
        total_beats: int = 16,
        warmup_beats: int = 4,
        max_match_window: float = 0.35,
    ) -> None:
        self.bpm: float = bpm
        self.beat_interval: float = 60.0 / bpm
        self.total_beats: int = total_beats
        self.warmup_beats: int = warmup_beats
        self.max_match_window: float = max_match_window

        self.start_time: float | None = None
        self.beat_times: list[float] = []
        self.recorded_deltas: list[float] = []
        self._matched_beats: set[int] = set()

    def start(self, now: float) -> None:
        """啟動校正節拍器，計算未來 16 個正式拍點的 monotonic 時間戳。"""
        self.start_time = now
        self.beat_times = [
            now + (self.warmup_beats + i) * self.beat_interval
            for i in range(self.total_beats)
        ]
        self.recorded_deltas.clear()
        self._matched_beats.clear()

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

        for idx, beat_t in enumerate(self.beat_times):
            if idx in self._matched_beats:
                continue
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

    def compute_offset(self) -> float:
        """計算所有記錄偏差的中位數（能有效排除單次誤觸離群值）。"""
        if not self.recorded_deltas:
            return 0.0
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