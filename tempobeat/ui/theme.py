"""Visual theme, layout constants, and CJK font loading for TempoBeat UI.

Designed for 1280x720 (720p) on Raspberry Pi 3B with pygame-ce / pygame.
"""

from __future__ import annotations

import os
from typing import Tuple

import pygame

SCREEN_WIDTH: int = 1280
SCREEN_HEIGHT: int = 720

Color = Tuple[int, int, int]

# Industrial factory steel palette (dark matte steel + high-contrast accents)
BG_COLOR: Color = (28, 32, 42)
BG_PULSE_COLOR: Color = (35, 40, 53)
INK: Color = (14, 16, 22)
TEXT_PRIMARY: Color = (240, 244, 250)
MUTED_INK: Color = (156, 166, 186)
WHITE: Color = (255, 255, 255)
PANEL_BG: Color = (42, 48, 62)
CARD_ALT: Color = (52, 60, 78)
TRACK_BG: Color = (22, 25, 34)
TRACK_BORDER: Color = (14, 16, 22)
LANE_DIVIDER: Color = (62, 70, 92)

# Note & feedback colors (high-contrast for color-blind accessibility)
CLAP_COLOR: Color = (59, 108, 226)      # Upper lane: Clap (cobalt blue)
CLAP_LIGHT: Color = (214, 228, 255)
KNOCK_COLOR: Color = (247, 200, 68)     # Lower lane: Knock (warm gold)
KNOCK_LIGHT: Color = (255, 245, 204)
REJECT_COLOR: Color = (138, 144, 160)   # Reject indicator (neutral gray)

PERFECT_COLOR: Color = (46, 196, 128)
GOOD_COLOR: Color = (59, 108, 226)
WRONG_COLOR: Color = (235, 83, 80)
MISS_COLOR: Color = (210, 60, 60)
FLASH_RED: Color = (235, 83, 80)

# Two horizontal lanes (right -> left scrolling)
JUDGE_X: int = 230
TRACK_LEFT: int = 140
TRACK_RIGHT: int = 1230
TRACK_WIDTH: int = TRACK_RIGHT - TRACK_LEFT
CLAP_LANE_Y: int = 275
KNOCK_LANE_Y: int = 465
LANE_HEIGHT: int = 92
LOOKAHEAD_SEC: float = 1.5
PAST_SEC: float = 0.25


def load_cjk_font(size: int, bold: bool = False) -> pygame.font.Font:
    """Load a Traditional Chinese font compatible with Windows and Raspberry Pi OS."""
    candidates = [
        # Raspberry Pi OS / Linux
        (
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
            if bold
            else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
        ),
        (
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc"
            if bold
            else "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"
        ),
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        # Windows
        "C:/Windows/Fonts/msjhbd.ttc" if bold else "C:/Windows/Fonts/msjh.ttc",
        "C:/Windows/Fonts/mingliu.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            return pygame.font.Font(path, size)
    matched = pygame.font.match_font(
        "notosanscjk,wenquanyizenhei,microsoftjhenghei,pingfang,simhei",
        bold=bold,
    )
    if matched:
        return pygame.font.Font(matched, size)
    return pygame.font.SysFont("sans", size, bold=bold)
