"""Keyboard input simulator / fallback for TempoBeat (DESIGN.md §2.5, §3.4).
F=拍手、J=敲擊，隨時都能用：開發階段的模擬輸入，也是 Demo 現場麥克風故障時的備援。
"""

from __future__ import annotations

import time
from typing import Iterable

import pygame

from tempobeat.shared.events import HitEvent, SoundLabel

# 預設按鍵對應：F 鍵為拍手、J 鍵為敲擊
DEFAULT_KEY_MAP: dict[int, SoundLabel] = {
    pygame.K_f: SoundLabel.CLAP,
    pygame.K_j: SoundLabel.KNOCK,
}


class KeyboardInputHandler:
    """將 pygame 鍵盤按下事件轉換成與音訊模組一致的 HitEvent。"""

    def __init__(
        self,
        key_map: dict[int, SoundLabel] | None = None,
    ) -> None:
        self.key_map: dict[int, SoundLabel] = (
            dict(key_map) if key_map is not None else dict(DEFAULT_KEY_MAP)
        )

    def process_pygame_events(
        self,
        events: Iterable[pygame.event.Event],
        now: float | None = None,
    ) -> list[HitEvent]:
        """過濾 KEYDOWN 事件，產生信心度 conf=1.0 的 HitEvent。"""
        hit_events: list[HitEvent] = []
        for ev in events:
            if ev.type != pygame.KEYDOWN:
                continue
            label = self.key_map.get(ev.key)
            if label is not None:
                # 嚴格使用 time.monotonic() 作為時間基準
                timestamp = now if now is not None else time.monotonic()
                hit_events.append(HitEvent(t=timestamp, label=label, conf=1.0))
        return hit_events