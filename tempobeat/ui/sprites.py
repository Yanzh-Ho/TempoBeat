"""Pre-rendered sprites, note icons, burst frames, and animated mascot for Pi 3B 60fps."""

from __future__ import annotations

import math
from typing import Dict, List

import pygame

from tempobeat.game.judge import JudgementType
from tempobeat.ui.theme import (
    BG_COLOR,
    CLAP_COLOR,
    CLAP_LIGHT,
    GOOD_COLOR,
    INK,
    KNOCK_COLOR,
    KNOCK_LIGHT,
    MISS_COLOR,
    PERFECT_COLOR,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    WHITE,
    WRONG_COLOR,
    Color,
    load_cjk_font,
)


def _draw_open_hands_icon(surf: pygame.Surface, cx: int, cy: int, color: Color) -> None:
    """Draw an open-hands clap icon (distinct silhouette for color-blind accessibility)."""
    # Left & right angled palms + fingers
    for side in (-1, 1):
        ox = cx + side * 9
        palm = pygame.Rect(0, 0, 12, 16)
        palm.center = (ox, cy + 4)
        pygame.draw.rect(surf, color, palm, border_radius=4)
        for f_idx, dx in enumerate((-4, 0, 4)):
            fx = ox + dx
            fy_top = cy - 11 - (2 if f_idx == 1 else 0)
            pygame.draw.line(surf, color, (fx, cy - 2), (fx, fy_top), 3)
    # Small clap spark lines at top
    pygame.draw.line(surf, color, (cx, cy - 16), (cx, cy - 21), 2)
    pygame.draw.line(surf, color, (cx - 7, cy - 14), (cx - 10, cy - 18), 2)
    pygame.draw.line(surf, color, (cx + 7, cy - 14), (cx + 10, cy - 18), 2)


def _draw_knuckle_fist_icon(surf: pygame.Surface, cx: int, cy: int, color: Color) -> None:
    """Draw a closed-fist knock icon (distinct silhouette from open hands)."""
    fist = pygame.Rect(0, 0, 28, 22)
    fist.center = (cx, cy - 1)
    pygame.draw.rect(surf, color, fist, border_radius=7)
    # Knuckle ridges
    for dx in (-8, 0, 8):
        pygame.draw.circle(surf, color, (cx + dx, cy - 10), 4)
    # Impact bar below fist
    pygame.draw.line(surf, color, (cx - 14, cy + 15), (cx + 14, cy + 15), 3)


def build_clap_note_sprite(radius: int = 34) -> pygame.Surface:
    """Pre-render the Clap note sprite (upper lane, cobalt blue, open-hands icon)."""
    size = radius * 2 + 12
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    c = size // 2
    pygame.draw.circle(surf, INK, (c + 3, c + 3), radius)
    pygame.draw.circle(surf, CLAP_COLOR, (c, c), radius)
    pygame.draw.circle(surf, CLAP_LIGHT, (c, c), radius - 6)
    pygame.draw.circle(surf, INK, (c, c), radius, width=3)
    _draw_open_hands_icon(surf, c, c, INK)
    return surf


def build_knock_note_sprite(radius: int = 34) -> pygame.Surface:
    """Pre-render the Knock note sprite (lower lane, warm gold, closed-fist icon)."""
    size = radius * 2 + 12
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    c = size // 2
    # Rounded square silhouette for extra shape contrast alongside circle
    box_sh = pygame.Rect(0, 0, radius * 2 - 4, radius * 2 - 4)
    box_sh.center = (c + 3, c + 3)
    pygame.draw.rect(surf, INK, box_sh, border_radius=16)

    box = pygame.Rect(0, 0, radius * 2 - 4, radius * 2 - 4)
    box.center = (c, c)
    pygame.draw.rect(surf, KNOCK_COLOR, box, border_radius=16)
    inner = box.inflate(-10, -10)
    pygame.draw.rect(surf, KNOCK_LIGHT, inner, border_radius=12)
    pygame.draw.rect(surf, INK, box, width=3, border_radius=16)
    _draw_knuckle_fist_icon(surf, c, c, INK)
    return surf


def build_burst_frames(color: Color, count: int = 8) -> List[pygame.Surface]:
    """Pre-render hit burst ring + particle frames (no per-frame alpha/blur math)."""
    frames: List[pygame.Surface] = []
    size = 170
    c = size // 2
    for i in range(count):
        t = i / max(1, count - 1)
        surf = pygame.Surface((size, size), pygame.SRCALPHA)
        alpha = int(235 * (1.0 - t))
        r = int(28 + t * 48)
        ring_col = (*color, alpha)
        pygame.draw.circle(surf, ring_col, (c, c), r, width=max(2, int(7 * (1.0 - t))))
        for k in range(8):
            ang = math.radians(k * 45 + i * 6)
            px = int(c + math.cos(ang) * (r + 8))
            py = int(c + math.sin(ang) * (r + 8))
            pr = max(2, int(6 * (1.0 - t)))
            pygame.draw.circle(surf, ring_col, (px, py), pr)
        frames.append(surf)
    return frames


def build_crushed_part_sprite() -> pygame.Surface:
    """Pre-render a squashed/crushed metal block for hydraulic press feedback."""
    surf = pygame.Surface((86, 36), pygame.SRCALPHA)
    pts = [(6, 26), (14, 12), (38, 15), (56, 9), (78, 16), (82, 28), (52, 32), (24, 30)]
    pygame.draw.polygon(surf, KNOCK_COLOR, pts)
    pygame.draw.polygon(surf, INK, pts, width=3)
    # Crack lines
    pygame.draw.line(surf, INK, (26, 15), (34, 27), 2)
    pygame.draw.line(surf, INK, (54, 12), (48, 28), 2)
    return surf


class SpriteBank:
    """Holds all pre-rendered surfaces for 60fps Pi 3B rendering."""

    def __init__(self) -> None:
        self.bg_plain = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
        self.bg_plain.fill(BG_COLOR)

        self.clap_note = build_clap_note_sprite()
        self.knock_note = build_knock_note_sprite()
        self.crushed_part = build_crushed_part_sprite()

        self.bursts: Dict[str, List[pygame.Surface]] = {
            "clap": build_burst_frames(CLAP_COLOR),
            "knock": build_burst_frames(KNOCK_COLOR),
            "wrong": build_burst_frames(WRONG_COLOR),
        }

        font_judge = load_cjk_font(34, bold=True)
        font_hint = load_cjk_font(20, bold=True)
        self.judge_surfaces: Dict[JudgementType, pygame.Surface] = {
            JudgementType.PERFECT: font_judge.render("PERFECT!", True, PERFECT_COLOR),
            JudgementType.GOOD: font_judge.render("GOOD", True, GOOD_COLOR),
            JudgementType.WRONG: font_judge.render("WRONG", True, WRONG_COLOR),
            JudgementType.MISS: font_judge.render("MISS", True, MISS_COLOR),
        }
        self.timing_surfaces: Dict[str, pygame.Surface] = {
            "EARLY": font_hint.render("EARLY", True, GOOD_COLOR),
            "LATE": font_hint.render("LATE", True, WRONG_COLOR),
        }


def draw_mascot(
    screen: pygame.Surface,
    cx: int,
    cy: int,
    now: float,
    accent_color: Color,
    bpm: float = 100.0,
    mood: str = "idle",
    scale: float = 1.0,
) -> None:
    """Draw the animated TempoBeat mascot synced to BPM."""
    beat_hz = max(0.8, bpm / 60.0)
    phase = now * beat_hz * math.pi
    bounce = abs(math.sin(phase)) * 7.0 * scale
    if mood == "happy":
        bounce += abs(math.sin(now * 14.0)) * 5.0 * scale
    elif mood == "miss":
        cx += int(math.sin(now * 42.0) * 4.0 * scale)

    x = int(cx)
    y = int(cy - bounce)
    s = scale

    # Ground shadow
    sh_w = int(max(18, 42 * s - bounce * 0.9))
    pygame.draw.ellipse(
        screen,
        (216, 220, 232),
        pygame.Rect(x - sh_w // 2, int(cy + 28 * s), sh_w, int(9 * s)),
    )

    # Antenna
    pulse = (math.sin(phase * 2) + 1) * 0.5
    ant_col = accent_color if pulse > 0.45 else KNOCK_COLOR
    pygame.draw.line(screen, INK, (x, int(y - 22 * s)), (x, int(y - 34 * s)), max(2, int(3 * s)))
    pygame.draw.circle(screen, ant_col, (x, int(y - 36 * s)), max(3, int(5 * s)))
    pygame.draw.circle(screen, INK, (x, int(y - 36 * s)), max(3, int(5 * s)), width=2)

    # Arms
    arm_wave = math.sin(phase) * 9.0 * s
    lx, rx = int(x - 27 * s), int(x + 27 * s)
    ly, ry = int(y + 6 * s - arm_wave), int(y + 6 * s + arm_wave)
    pygame.draw.line(screen, INK, (int(x - 16 * s), int(y + 6 * s)), (lx, ly), max(2, int(4 * s)))
    pygame.draw.line(screen, INK, (int(x + 16 * s), int(y + 6 * s)), (rx, ry), max(2, int(4 * s)))
    for hx, hy in ((lx, ly), (rx, ry)):
        pygame.draw.circle(screen, KNOCK_COLOR, (hx, hy), max(3, int(5 * s)))
        pygame.draw.circle(screen, INK, (hx, hy), max(3, int(5 * s)), width=2)

    # Feet & body
    pygame.draw.ellipse(screen, INK, pygame.Rect(int(x - 14 * s), int(y + 20 * s), int(10 * s), int(7 * s)))
    pygame.draw.ellipse(screen, INK, pygame.Rect(int(x + 4 * s), int(y + 20 * s), int(10 * s), int(7 * s)))
    body_r = pygame.Rect(int(x - 21 * s), int(y - 20 * s), int(42 * s), int(42 * s))
    pygame.draw.rect(screen, WHITE, body_r, border_radius=max(6, int(14 * s)))
    pygame.draw.rect(screen, INK, body_r, width=max(2, int(3 * s)), border_radius=max(6, int(14 * s)))

    # Headphones
    pygame.draw.arc(
        screen,
        INK,
        pygame.Rect(int(x - 24 * s), int(y - 25 * s), int(48 * s), int(34 * s)),
        0.15,
        math.pi - 0.15,
        max(2, int(3 * s)),
    )
    for ex in (int(x - 24 * s), int(x + 18 * s)):
        cup = pygame.Rect(ex, int(y - 10 * s), int(7 * s), int(18 * s))
        pygame.draw.rect(screen, accent_color, cup, border_radius=4)
        pygame.draw.rect(screen, INK, cup, width=2, border_radius=4)

    # Face screen
    face_r = pygame.Rect(int(x - 14 * s), int(y - 11 * s), int(28 * s), int(22 * s))
    pygame.draw.rect(screen, INK, face_r, border_radius=max(4, int(7 * s)))

    blink = (now % 3.6) < 0.12
    eye_y = int(y - 1 * s)
    if mood == "happy":
        pygame.draw.arc(screen, PERFECT_COLOR, pygame.Rect(int(x - 10 * s), int(eye_y - 4 * s), int(7 * s), int(7 * s)), 0, math.pi, 2)
        pygame.draw.arc(screen, PERFECT_COLOR, pygame.Rect(int(x + 3 * s), int(eye_y - 4 * s), int(7 * s), int(7 * s)), 0, math.pi, 2)
    elif mood == "miss":
        pygame.draw.line(screen, WRONG_COLOR, (int(x - 9 * s), int(eye_y - 3 * s)), (int(x - 4 * s), int(eye_y + 2 * s)), 2)
        pygame.draw.line(screen, WRONG_COLOR, (int(x - 9 * s), int(eye_y + 2 * s)), (int(x - 4 * s), int(eye_y - 3 * s)), 2)
        pygame.draw.line(screen, WRONG_COLOR, (int(x + 4 * s), int(eye_y - 3 * s)), (int(x + 9 * s), int(eye_y + 2 * s)), 2)
        pygame.draw.line(screen, WRONG_COLOR, (int(x + 4 * s), int(eye_y + 2 * s)), (int(x + 9 * s), int(eye_y - 3 * s)), 2)
    elif blink:
        pygame.draw.line(screen, KNOCK_COLOR, (int(x - 10 * s), eye_y), (int(x - 4 * s), eye_y), 2)
        pygame.draw.line(screen, KNOCK_COLOR, (int(x + 4 * s), eye_y), (int(x + 10 * s), eye_y), 2)
    else:
        pygame.draw.circle(screen, KNOCK_COLOR, (int(x - 7 * s), eye_y), max(2, int(3 * s)))
        pygame.draw.circle(screen, KNOCK_COLOR, (int(x + 7 * s), eye_y), max(2, int(3 * s)))
