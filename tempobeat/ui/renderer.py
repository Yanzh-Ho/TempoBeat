"""Main UI renderer implementing RendererProtocol for TempoBeat (720p, 60fps)."""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pygame

from tempobeat.game.judge import (
    JudgementType,
    JudgeOutcome,
    TimingOffsetHint,
)
from tempobeat.game.loop import GameContext, GameState
from tempobeat.shared.chart import Chart, load_chart
from tempobeat.shared.events import HitEvent, SoundLabel
from tempobeat.ui.sprites import SpriteBank, draw_mascot
from tempobeat.ui.theme import (
    BG_PULSE_COLOR,
    CARD_ALT,
    CLAP_COLOR,
    CLAP_LANE_Y,
    CLAP_LIGHT,
    FLASH_RED,
    GOOD_COLOR,
    INK,
    JUDGE_X,
    KNOCK_COLOR,
    KNOCK_LANE_Y,
    KNOCK_LIGHT,
    LANE_DIVIDER,
    LANE_HEIGHT,
    LOOKAHEAD_SEC,
    MISS_COLOR,
    MUTED_INK,
    PAST_SEC,
    PERFECT_COLOR,
    REJECT_COLOR,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    TRACK_BG,
    TRACK_LEFT,
    TRACK_RIGHT,
    TRACK_WIDTH,
    WHITE,
    WRONG_COLOR,
    Color,
    load_cjk_font,
)


def _ease_out_back(t: float) -> float:
    c1 = 1.70158
    c3 = c1 + 1.0
    x = max(0.0, min(1.0, t)) - 1.0
    return 1.0 + c3 * x * x * x + c1 * x * x


class TempoBeatRenderer:
    """Implements RendererProtocol for all 5 TempoBeat screens."""

    def __init__(self) -> None:
        self.sprites = SpriteBank()
        self.font_xl = load_cjk_font(48, bold=True)
        self.font_lg = load_cjk_font(32, bold=True)
        self.font_md = load_cjk_font(22, bold=True)
        self.font_sm = load_cjk_font(17, bold=False)

        self._chart_cache: Dict[Path, Chart] = {}
        self._last_seen_judgement: Optional[JudgeOutcome] = None
        self._last_seen_detection: Optional[HitEvent] = None
        self._bursts: List[Tuple[str, int, int, float]] = []  # (key, x, y, start_t)
        self._crushed: List[Tuple[int, int, float]] = []  # (x, y, start_t)
        self._claw_anim_until: float = 0.0
        self._press_anim_until: float = 0.0
        self._judge_popup: Optional[Tuple[JudgeOutcome, float]] = None
        self._miss_flash_until: float = 0.0
        self._combo_pulse_until: float = 0.0
        self._mascot_mood: str = "idle"
        self._mascot_mood_until: float = 0.0

    def _get_chart_info(self, path: Path) -> Optional[Chart]:
        if path not in self._chart_cache:
            try:
                self._chart_cache[path] = load_chart(path)
            except Exception:
                return None
        return self._chart_cache[path]

    def _draw_card(
        self,
        screen: pygame.Surface,
        rect: pygame.Rect,
        fill: Color,
        radius: int = 16,
        shadow: int = 5,
        border_w: int = 3,
    ) -> None:
        if shadow > 0:
            sh = pygame.Rect(rect.x + shadow, rect.y + shadow, rect.w, rect.h)
            pygame.draw.rect(screen, INK, sh, border_radius=radius)
        pygame.draw.rect(screen, fill, rect, border_radius=radius)
        pygame.draw.rect(screen, INK, rect, width=border_w, border_radius=radius)

    def _draw_text(
        self,
        screen: pygame.Surface,
        text: str,
        font: pygame.font.Font,
        color: Color,
        x: int,
        y: int,
        center: bool = False,
    ) -> pygame.Rect:
        surf = font.render(text, True, color)
        rect = surf.get_rect(center=(x, y)) if center else surf.get_rect(topleft=(x, y))
        screen.blit(surf, rect)
        return rect

    def _draw_header_bar(self, screen: pygame.Surface, ctx: GameContext, subtitle: str) -> None:
        pygame.draw.rect(screen, INK, (0, 0, SCREEN_WIDTH, 56))
        badge = pygame.Rect(20, 11, 34, 34)
        pygame.draw.rect(screen, CLAP_COLOR, badge, border_radius=8)
        self._draw_text(screen, "T", self.font_md, WHITE, badge.centerx, badge.centery, center=True)
        self._draw_text(screen, "TempoBeat", self.font_md, WHITE, 64, 15)
        self._draw_text(screen, subtitle, self.font_sm, (190, 198, 220), 210, 18)

        mode_txt = "鍵盤模擬 [K]：F 拍手 / J 敲擊" if ctx.keyboard_mode else "麥克風偵測模式（[K] 切換鍵盤）"
        mode_col = KNOCK_COLOR if ctx.keyboard_mode else PERFECT_COLOR
        pill = pygame.Rect(SCREEN_WIDTH - 320, 12, 300, 32)
        pygame.draw.rect(screen, (44, 50, 70), pill, border_radius=16)
        self._draw_text(screen, mode_txt, self.font_sm, mode_col, pill.centerx, pill.centery, center=True)

    def render(self, screen: pygame.Surface, ctx: GameContext) -> None:
        now = time.monotonic()
        if ctx.state == GameState.TITLE:
            self._render_title(screen, ctx, now)
        elif ctx.state == GameState.SONG_SELECT:
            self._render_song_select(screen, ctx, now)
        elif ctx.state == GameState.CALIBRATION:
            self._render_calibration(screen, ctx, now)
        elif ctx.state == GameState.PLAYING:
            self._render_playing(screen, ctx, now)
        elif ctx.state == GameState.RESULT:
            self._render_result(screen, ctx, now)

    # ------------------------------------------------------------------
    # 1. TITLE
    # ------------------------------------------------------------------
    def _render_title(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        self._draw_header_bar(screen, ctx, "Raspberry Pi 雙軌節奏遊戲")

        card = pygame.Rect(190, 130, 900, 470)
        self._draw_card(screen, card, WHITE, radius=24, shadow=8, border_w=3)

        draw_mascot(screen, 640, 235, now, CLAP_COLOR, bpm=100.0, mood="idle", scale=1.55)
        self._draw_text(screen, "TempoBeat", self.font_xl, INK, 640, 340, center=True)
        self._draw_text(
            screen,
            "拍手（上軌） × 敲擊（下軌）雙重節奏挑戰",
            self.font_md,
            MUTED_INK,
            640,
            395,
            center=True,
        )

        # Visual legend for Clap & Knock
        clap_pill = pygame.Rect(310, 440, 290, 62)
        self._draw_card(screen, clap_pill, CLAP_LIGHT, radius=14, shadow=3, border_w=2)
        screen.blit(pygame.transform.smoothscale(self.sprites.clap_note, (44, 44)), (326, 449))
        self._draw_text(screen, "上軌：拍手 CLAP [F]", self.font_md, INK, 382, 458)

        knock_pill = pygame.Rect(680, 440, 290, 62)
        self._draw_card(screen, knock_pill, KNOCK_LIGHT, radius=14, shadow=3, border_w=2)
        screen.blit(pygame.transform.smoothscale(self.sprites.knock_note, (44, 44)), (696, 449))
        self._draw_text(screen, "下軌：敲擊 KNOCK [J]", self.font_md, INK, 752, 458)

        pulse = (math.sin(now * 4.0) + 1.0) * 0.5
        btn_col = CLAP_COLOR if pulse > 0.35 else (76, 126, 240)
        start_btn = pygame.Rect(450, 526, 380, 52)
        self._draw_card(screen, start_btn, btn_col, radius=14, shadow=4, border_w=3)
        self._draw_text(screen, "按 Enter 或 Space 開始選歌", self.font_md, WHITE, start_btn.centerx, start_btn.centery, center=True)

    # ------------------------------------------------------------------
    # 2. SONG_SELECT
    # ------------------------------------------------------------------
    def _render_song_select(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        self._draw_header_bar(screen, ctx, "工廠輸送帶音遊系統（選擇曲目後進入 15 秒校正）")

        # 左上角標題膠囊與大標題（比照原版節拍器特工主選單風格）
        pill = pygame.Rect(54, 74, 240, 28)
        pygame.draw.rect(screen, INK, pill, border_radius=14)
        pygame.draw.circle(screen, PERFECT_COLOR, (pill.x + 16, pill.centery), 5)
        self._draw_text(screen, "TEMPOBEAT // FACTORY", self.font_sm, WHITE, pill.x + 28, pill.y + 4)

        self._draw_text(screen, "節拍器特工", self.font_xl, INK, 54, 108)
        self._draw_text(screen, "選擇曲目並按 Enter / Space 開始，將先進入 15 秒延遲校正", self.font_sm, MUTED_INK, 315, 132)

        # 右上角快捷提示徽章
        top_hint = pygame.Rect(SCREEN_WIDTH - 294, 80, 240, 36)
        self._draw_card(screen, top_hint, KNOCK_COLOR, radius=10, shadow=3, border_w=2)
        self._draw_text(screen, "拍手 [F]  /  敲擊 [J]", self.font_sm, INK, top_hint.centerx, top_hint.centery, center=True)

        charts = ctx.available_charts
        if not charts:
            empty = pygame.Rect(240, 220, 800, 220)
            self._draw_card(screen, empty, WHITE, radius=20, shadow=5)
            self._draw_text(screen, "找不到譜面檔案（請確認 charts/ 目錄）", self.font_md, WRONG_COLOR, empty.centerx, empty.centery, center=True)
            return

        selected_chart = self._get_chart_info(charts[ctx.selected_chart_index])
        cur_bpm = selected_chart.bpm if selected_chart else 100.0
        draw_mascot(screen, 855, 118, now, CLAP_COLOR, bpm=cur_bpm, mood="idle", scale=0.92)
        bubble = pygame.Rect(895, 78, 86, 42)
        self._draw_card(screen, bubble, WHITE, radius=10, shadow=3, border_w=2)
        self._draw_text(screen, "開工！", self.font_sm, CLAP_COLOR, bubble.centerx, bubble.centery, center=True)

        count = len(charts)
        card_w = min(272, max(230, (1180 - (count - 1) * 20) // count))
        total_w = count * card_w + (count - 1) * 20
        start_x = (SCREEN_WIDTH - total_w) // 2

        diff_meta = {
            "happy birthday": ("EASY", "簡單", 1, KNOCK_COLOR, "基礎節拍入門挑戰"),
            "attention": ("NORMAL", "一般", 2, CLAP_COLOR, "乾淨鼓點與貝斯律動"),
            "apt.": ("HARD", "困難", 3, (168, 85, 247), "高速切分副歌連段"),
            "inmu king": ("EXTREME", "非常困難", 4, WRONG_COLOR, "完整長曲魔王連打"),
        }
        fallback_tiers = [
            ("EASY", "簡單", 1, KNOCK_COLOR, "基礎節拍挑戰"),
            ("NORMAL", "一般", 2, CLAP_COLOR, "標準節奏挑戰"),
            ("HARD", "困難", 3, (168, 85, 247), "進階高密度連打"),
            ("EXTREME", "非常困難", 4, WRONG_COLOR, "完整長曲魔王關"),
        ]

        for idx, path in enumerate(charts):
            chart = self._get_chart_info(path)
            selected = idx == ctx.selected_chart_index
            title = chart.title if chart else path.stem
            tier_key = title.strip().lower()
            diff_sub, diff_label, stars, accent, desc_txt = diff_meta.get(
                tier_key, fallback_tiers[idx % len(fallback_tiers)]
            )

            rect = pygame.Rect(start_x + idx * (card_w + 20), 184 - (10 if selected else 0), card_w, 425)
            self._draw_card(screen, rect, CARD_ALT if selected else WHITE, radius=20, shadow=8 if selected else 4)

            strip = pygame.Rect(rect.x + 20, rect.y + 18, rect.w - 40, 9)
            pygame.draw.rect(screen, accent, strip, border_radius=5)
            pygame.draw.rect(screen, INK, strip, width=2, border_radius=5)

            badge = pygame.Rect(rect.centerx - 58, rect.y + 38, 116, 26)
            pygame.draw.rect(screen, INK, badge, border_radius=13)
            self._draw_text(screen, diff_sub, self.font_sm, accent, badge.centerx, badge.centery, center=True)

            icon = self.sprites.clap_note if idx % 2 == 0 else self.sprites.knock_note
            screen.blit(pygame.transform.smoothscale(icon, (48, 48)), (rect.centerx - 24, rect.y + 74))

            bpm_txt = f"節奏速度：{int(round(chart.bpm))} BPM" if chart else "-- BPM"
            meta_txt = f"{title} • {len(chart.notes)} 顆音符" if chart else title

            self._draw_text(screen, diff_label, self.font_lg, INK, rect.centerx, rect.y + 148, center=True)
            self._draw_text(screen, "★" * stars + "☆" * (4 - stars), self.font_md, KNOCK_COLOR, rect.centerx, rect.y + 188, center=True)

            pygame.draw.line(screen, (225, 228, 236), (rect.x + 22, rect.y + 216), (rect.right - 22, rect.y + 216), 2)
            self._draw_text(screen, bpm_txt, self.font_md, INK, rect.centerx, rect.y + 246, center=True)
            self._draw_text(screen, desc_txt, self.font_sm, accent, rect.centerx, rect.y + 278, center=True)
            self._draw_text(screen, meta_txt, self.font_sm, MUTED_INK, rect.centerx, rect.y + 306, center=True)

            btn = pygame.Rect(rect.x + 28, rect.bottom - 68, rect.w - 56, 46)
            self._draw_card(screen, btn, accent if selected else (235, 238, 245), radius=12, shadow=3, border_w=2)
            txt_col = WHITE if (selected and accent != KNOCK_COLOR) else INK
            self._draw_text(screen, "▶  開始挑戰" if selected else "方向鍵切換", self.font_md, txt_col, btn.centerx, btn.centery, center=True)

    # ------------------------------------------------------------------
    # 3. CALIBRATION
    # ------------------------------------------------------------------
    def _render_calibration(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        self._draw_header_bar(screen, ctx, "開局延遲校正（約 15 秒）")

        cal = ctx.calibration
        if cal is None:
            return

        beat_idx = cal.get_current_beat_index(now)
        beat_prog = ((now - (cal.start_time or now)) / cal.beat_interval) % 1.0
        is_flash = beat_prog < 0.22

        card = pygame.Rect(210, 120, 860, 500)
        self._draw_card(screen, card, WHITE, radius=24, shadow=8)

        self._draw_text(screen, "請跟著節拍器穩定拍手或敲擊", self.font_lg, INK, 640, 175, center=True)

        # Visual metronome orb
        orb_col = KNOCK_COLOR if beat_idx < 0 else CLAP_COLOR
        orb_r = 68 if is_flash else 54
        pygame.draw.circle(screen, INK, (644, 314), orb_r)
        pygame.draw.circle(screen, orb_col if is_flash else WHITE, (640, 310), orb_r)
        pygame.draw.circle(screen, INK, (640, 310), orb_r, width=4)

        if beat_idx < 0:
            label = f"預備 {abs(beat_idx)}"
            sub = "準備好手部位置，預備拍結束後開始收集"
        else:
            clamped = min(beat_idx + 1, cal.total_beats)
            label = f"{clamped} / {cal.total_beats}"
            sub = f"已收集有效打擊：{len(cal.recorded_deltas)} 筆"

        self._draw_text(screen, label, self.font_lg, INK, 640, 310, center=True)
        self._draw_text(screen, sub, self.font_md, MUTED_INK, 640, 420, center=True)

        # Progress bar
        bar_bg = pygame.Rect(310, 470, 660, 26)
        pygame.draw.rect(screen, (226, 230, 240), bar_bg, border_radius=13)
        ratio = max(0.0, min(1.0, (beat_idx + 1) / max(1, cal.total_beats))) if beat_idx >= 0 else 0.0
        if ratio > 0:
            fill_r = pygame.Rect(bar_bg.x, bar_bg.y, int(bar_bg.w * ratio), bar_bg.h)
            pygame.draw.rect(screen, PERFECT_COLOR, fill_r, border_radius=13)
        pygame.draw.rect(screen, INK, bar_bg, width=3, border_radius=13)

        # Detection preview
        det_txt = "等待打擊訊號..."
        det_col = MUTED_INK
        if ctx.last_detection is not None:
            ev = ctx.last_detection
            det_txt = f"偵測：{ev.label.value.upper()} ({ev.conf:.2f})"
            det_col = REJECT_COLOR if ev.label == SoundLabel.REJECT else PERFECT_COLOR
        self._draw_text(screen, det_txt, self.font_md, det_col, 640, 548, center=True)

    # ------------------------------------------------------------------
    # 4. PLAYING
    # ------------------------------------------------------------------
    def _render_playing(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        tl = ctx.timeline
        if tl is None:
            screen.blit(self.sprites.bg_plain, (0, 0))
            return

        # Trigger mechanical animations on detection (claw snap / hydraulic slam)
        if ctx.last_detection is not None and ctx.last_detection is not self._last_seen_detection:
            self._last_seen_detection = ctx.last_detection
            if ctx.last_detection.label == SoundLabel.CLAP:
                self._claw_anim_until = now + 0.18
            elif ctx.last_detection.label == SoundLabel.KNOCK:
                self._press_anim_until = now + 0.18

        # Track new judgement events for visual feedback
        if ctx.last_judgement is not None and ctx.last_judgement is not self._last_seen_judgement:
            self._last_seen_judgement = ctx.last_judgement
            out = ctx.last_judgement
            self._judge_popup = (out, now)
            if out.judgement in (JudgementType.PERFECT, JudgementType.GOOD) and out.note is not None:
                key = "clap" if out.note.label == SoundLabel.CLAP else "knock"
                ly = CLAP_LANE_Y if out.note.label == SoundLabel.CLAP else KNOCK_LANE_Y
                self._bursts.append((key, JUDGE_X, ly, now))
                if out.note.label == SoundLabel.CLAP:
                    self._claw_anim_until = now + 0.18
                else:
                    self._press_anim_until = now + 0.20
                    self._crushed.append((JUDGE_X, ly, now))
                self._combo_pulse_until = now + 0.16
                self._mascot_mood = "happy"
                self._mascot_mood_until = now + 0.45
            elif out.judgement in (JudgementType.WRONG, JudgementType.MISS):
                ly = (
                    CLAP_LANE_Y
                    if (out.note is not None and out.note.label == SoundLabel.CLAP)
                    else KNOCK_LANE_Y
                )
                self._bursts.append(("wrong", JUDGE_X, ly, now))
                self._miss_flash_until = now + 0.14
                self._mascot_mood = "miss"
                self._mascot_mood_until = now + 0.45

        if now > self._mascot_mood_until:
            self._mascot_mood = "idle"

        # Subtle background pulse on beat (cheap solid fill)
        song_t = tl.get_song_time(now)
        beat_sec = 60.0 / max(1.0, tl.chart.bpm)
        beat_phase = (song_t / beat_sec) % 1.0
        if beat_phase < 0.16:
            screen.fill(BG_PULSE_COLOR)
        else:
            screen.blit(self.sprites.bg_plain, (0, 0))

        self._draw_header_bar(screen, ctx, f"{tl.chart.title}  •  {int(tl.chart.bpm)} BPM")

        # Top HUD: HP (5 lives), Score, Combo, Mascot
        tracker = tl.judge_engine.tracker
        hp_col = PERFECT_COLOR if tracker.hp >= 4 else (KNOCK_COLOR if tracker.hp >= 2 else WRONG_COLOR)
        hp_box = pygame.Rect(28, 74, 270, 82)
        self._draw_card(screen, hp_box, (255, 232, 232) if now < self._miss_flash_until else WHITE, radius=14, shadow=4)
        self._draw_text(screen, f"生命 HP  {tracker.hp}/{tracker.max_hp}", self.font_sm, INK, 46, 84)
        for seg in range(tracker.max_hp):
            seg_r = pygame.Rect(46 + seg * 46, 114, 40, 24)
            if seg < tracker.hp:
                pygame.draw.rect(screen, hp_col, seg_r, border_radius=6)
            else:
                pygame.draw.rect(screen, (226, 230, 240), seg_r, border_radius=6)
            pygame.draw.rect(screen, INK, seg_r, width=2, border_radius=6)

        hud_left = pygame.Rect(316, 74, 250, 82)
        self._draw_card(screen, hud_left, WHITE, radius=14, shadow=4)
        self._draw_text(screen, "SCORE", self.font_sm, MUTED_INK, 336, 84)
        self._draw_text(screen, f"{tracker.score:,}", self.font_lg, INK, 336, 108)

        combo_scale = 1.18 if now < self._combo_pulse_until else 1.0
        hud_mid = pygame.Rect(584, 74, 190, 82)
        self._draw_card(screen, hud_mid, WHITE, radius=14, shadow=4)
        self._draw_text(screen, "COMBO", self.font_sm, MUTED_INK, hud_mid.centerx, 90, center=True)
        combo_col = CLAP_COLOR if tracker.combo >= 10 else INK
        combo_surf = self.font_lg.render(f"{tracker.combo}", True, combo_col)
        if combo_scale != 1.0:
            cw, ch = combo_surf.get_size()
            combo_surf = pygame.transform.smoothscale(combo_surf, (int(cw * combo_scale), int(ch * combo_scale)))
        screen.blit(combo_surf, combo_surf.get_rect(center=(hud_mid.centerx, 126)))

        draw_mascot(screen, 845, 114, now, CLAP_COLOR, bpm=tl.chart.bpm, mood=self._mascot_mood, scale=0.88)

        # Two horizontal factory conveyor belts (upper = CLAP claw, lower = KNOCK press)
        scroll = int((song_t * 280) % 48)
        for lane_y, lane_col, label_txt, sub_txt in (
            (CLAP_LANE_Y, CLAP_COLOR, "夾爪", "CLAP [F]"),
            (KNOCK_LANE_Y, KNOCK_COLOR, "液壓", "KNOCK [J]"),
        ):
            belt_h = 46
            belt_rect = pygame.Rect(TRACK_LEFT, lane_y + 12, TRACK_WIDTH, belt_h)
            self._draw_card(screen, belt_rect, TRACK_BG, radius=18, shadow=5, border_w=3)
            # Moving conveyor cleats
            for sx in range(TRACK_RIGHT - 36 - scroll, TRACK_LEFT + 22, -48):
                pygame.draw.line(screen, LANE_DIVIDER, (sx, belt_rect.y + 8), (sx - 10, belt_rect.bottom - 8), 4)
            # Roller gears at belt ends
            for gx in (TRACK_LEFT + 22, TRACK_RIGHT - 22):
                pygame.draw.circle(screen, (90, 98, 122), (gx, belt_rect.centery), 14)
                pygame.draw.circle(screen, INK, (gx, belt_rect.centery), 14, width=3)
                pygame.draw.circle(screen, lane_col, (gx, belt_rect.centery), 5)

            # Left lane badge
            tag = pygame.Rect(28, lane_y - 26, 96, 72)
            self._draw_card(screen, tag, lane_col, radius=14, shadow=3, border_w=3)
            tcol = WHITE if lane_col == CLAP_COLOR else INK
            self._draw_text(screen, label_txt, self.font_md, tcol, tag.centerx, tag.centery - 12, center=True)
            self._draw_text(screen, sub_txt, self.font_sm, tcol, tag.centerx, tag.centery + 14, center=True)

            # Target pad on conveyor at JUDGE_X (flashes brightly when triggered)
            is_hit_lit = (
                (lane_y == CLAP_LANE_Y and now < self._claw_anim_until)
                or (lane_y == KNOCK_LANE_Y and now < self._press_anim_until)
            )
            pad = pygame.Rect(JUDGE_X - 36, belt_rect.y - 4, 72, 14)
            pygame.draw.rect(screen, WHITE if is_hit_lit else lane_col, pad, border_radius=6)
            pygame.draw.rect(screen, INK, pad, width=2, border_radius=6)

            # Exact hit target reticle & vertical guide line aligned with note center (JUDGE_X, lane_y - 10)
            target_y = lane_y - 10
            pygame.draw.line(screen, WHITE if is_hit_lit else lane_col, (JUDGE_X, target_y - 36), (JUDGE_X, belt_rect.bottom), 3)
            pygame.draw.circle(screen, WHITE if is_hit_lit else lane_col, (JUDGE_X, target_y), 30, width=3)

        # Scroll notes right -> left riding on top of the conveyor belts
        span = TRACK_RIGHT - JUDGE_X - 42
        visible = tl.get_visible_notes(now, lookahead_sec=LOOKAHEAD_SEC, past_sec=PAST_SEC)
        for vn in visible:
            nx = int(JUDGE_X + (vn.time_until_hit / LOOKAHEAD_SEC) * span)
            if vn.note.label == SoundLabel.CLAP:
                sprite = self.sprites.clap_note
                ny = CLAP_LANE_Y - 10
            else:
                sprite = self.sprites.knock_note
                ny = KNOCK_LANE_Y - 10
            screen.blit(sprite, sprite.get_rect(center=(nx, ny)))

        # Robotic Claw on Upper Lane (CLAP)
        claw_active = now < self._claw_anim_until
        claw_grip = 1.0 - max(0.0, (self._claw_anim_until - now) / 0.18) if claw_active else 0.0
        claw_drop = int(26 * math.sin(claw_grip * math.pi)) if claw_active else 0
        claw_spread = 10 if (claw_active and 0.25 < claw_grip < 0.8) else 34
        claw_y = CLAP_LANE_Y - 68 + claw_drop
        pygame.draw.rect(screen, (90, 98, 120), (JUDGE_X - 7, 168, 14, max(12, claw_y - 168)))
        pygame.draw.rect(screen, INK, (JUDGE_X - 7, 168, 14, max(12, claw_y - 168)), width=2)
        head = pygame.Rect(JUDGE_X - 24, claw_y - 12, 48, 22)
        self._draw_card(screen, head, CLAP_COLOR if claw_active else (140, 150, 175), radius=8, shadow=2, border_w=2)
        # Left & right pincers
        pygame.draw.lines(screen, INK, False, [(JUDGE_X - 16, claw_y + 10), (JUDGE_X - claw_spread, claw_y + 34), (JUDGE_X - claw_spread + 12, claw_y + 52)], 6)
        pygame.draw.lines(screen, INK, False, [(JUDGE_X + 16, claw_y + 10), (JUDGE_X + claw_spread, claw_y + 34), (JUDGE_X + claw_spread - 12, claw_y + 52)], 6)

        # Hydraulic Press on Lower Lane (KNOCK)
        press_active = now < self._press_anim_until
        press_t = 1.0 - max(0.0, (self._press_anim_until - now) / 0.18) if press_active else 0.0
        press_drop = int(42 * math.sin(press_t * math.pi)) if press_active else 0
        press_y = KNOCK_LANE_Y - 76 + press_drop
        # Piston shaft
        pygame.draw.rect(screen, (150, 158, 178), (JUDGE_X - 11, KNOCK_LANE_Y - 125, 22, max(14, press_y - (KNOCK_LANE_Y - 125))))
        pygame.draw.rect(screen, INK, (JUDGE_X - 11, KNOCK_LANE_Y - 125, 22, max(14, press_y - (KNOCK_LANE_Y - 125))), width=2)
        # Heavy press head with hazard yellow/black stripe
        p_head = pygame.Rect(JUDGE_X - 42, press_y, 84, 34)
        self._draw_card(screen, p_head, KNOCK_COLOR if press_active else (225, 185, 58), radius=8, shadow=3, border_w=3)
        for hx in range(p_head.x + 12, p_head.right - 10, 18):
            pygame.draw.line(screen, INK, (hx, p_head.y + 4), (hx - 8, p_head.bottom - 4), 4)

        # Squashed metal debris flying out after hydraulic press slam
        active_crushed: List[Tuple[int, int, float]] = []
        for cx, cy, c_start in self._crushed:
            age = now - c_start
            if age < 0.35:
                prog = age / 0.35
                dx = int(prog * 36)
                dy = int(-16 * math.sin(prog * math.pi))
                screen.blit(self.sprites.crushed_part, self.sprites.crushed_part.get_rect(center=(cx - dx, cy + 6 + dy)))
                active_crushed.append((cx, cy, c_start))
        self._crushed = active_crushed

        # Pre-rendered hit burst animations
        active_bursts: List[Tuple[str, int, int, float]] = []
        for b_key, bx, by, b_start in self._bursts:
            age = now - b_start
            frames = self.sprites.bursts[b_key]
            idx = int(age / 0.032)
            if 0 <= idx < len(frames):
                frm = frames[idx]
                screen.blit(frm, frm.get_rect(center=(bx, by)))
                active_bursts.append((b_key, bx, by, b_start))
        self._bursts = active_bursts

        # Judgement popup with easing
        if self._judge_popup is not None:
            out, pop_t = self._judge_popup
            age = now - pop_t
            if age < 0.55 and out.judgement in self.sprites.judge_surfaces:
                prog = min(1.0, age / 0.16)
                scale = 0.7 + 0.3 * _ease_out_back(prog)
                y_off = int(-18 * min(1.0, age / 0.35))
                jsurf = self.sprites.judge_surfaces[out.judgement]
                jw, jh = jsurf.get_size()
                scaled = pygame.transform.smoothscale(jsurf, (max(1, int(jw * scale)), max(1, int(jh * scale))))
                screen.blit(scaled, scaled.get_rect(center=(JUDGE_X + 120, 195 + y_off)))

                if out.judgement == JudgementType.GOOD and out.timing_hint != TimingOffsetHint.NONE:
                    hsurf = self.sprites.timing_surfaces[out.timing_hint.value]
                    screen.blit(hsurf, hsurf.get_rect(center=(JUDGE_X + 120, 224 + y_off)))
            elif age < 0.35 and out.judgement == JudgementType.IGNORE:
                self._draw_text(screen, "空打（未對準音符）", self.font_sm, MUTED_INK, JUDGE_X + 120, 195, center=True)

        # 3-second preparation countdown overlay before music starts
        if ctx.countdown_sec > 0:
            cd_num = int(math.ceil(ctx.countdown_sec))
            cd_box = pygame.Rect(SCREEN_WIDTH // 2 - 150, 165, 300, 96)
            self._draw_card(screen, cd_box, KNOCK_COLOR, radius=18, shadow=5, border_w=3)
            self._draw_text(screen, f"準備倒數  {cd_num}", self.font_lg, INK, cd_box.centerx, cd_box.centery - 10, center=True)
            self._draw_text(screen, "雙手就位：F 拍手 / J 敲擊", self.font_sm, INK, cd_box.centerx, cd_box.centery + 24, center=True)

        # Detection indicator beside the judge line (shows CLAP / KNOCK / REJECT)
        det_box = pygame.Rect(TRACK_LEFT, 545, 340, 56)
        self._draw_card(screen, det_box, WHITE, radius=14, shadow=4)
        if ctx.last_detection is not None:
            ev = ctx.last_detection
            if ev.label == SoundLabel.CLAP:
                dcol = CLAP_COLOR
            elif ev.label == SoundLabel.KNOCK:
                dcol = KNOCK_COLOR
            else:
                dcol = REJECT_COLOR
            pygame.draw.circle(screen, dcol, (det_box.x + 26, det_box.centery), 10)
            self._draw_text(
                screen,
                f"偵測：{ev.label.value.upper()}  {ev.conf:.2f}",
                self.font_md,
                INK if ev.label != SoundLabel.REJECT else REJECT_COLOR,
                det_box.x + 48,
                det_box.y + 15,
            )
        else:
            self._draw_text(screen, "偵測指示器：等待輸入...", self.font_md, MUTED_INK, det_box.x + 22, det_box.y + 15)

        # Bottom offset & song progress bar
        judged_cnt = sum(tl.judge_engine.judged)
        total_cnt = max(1, len(tl.chart.notes))
        prog_ratio = judged_cnt / total_cnt
        self._draw_text(
            screen,
            f"進度：{judged_cnt} / {total_cnt} 顆 ({int(prog_ratio * 100)}%)   |   offset: {ctx.audio_offset * 1000:+.0f} ms",
            self.font_sm,
            MUTED_INK,
            515,
            548,
        )
        pbar_bg = pygame.Rect(515, 578, 715, 20)
        pygame.draw.rect(screen, (226, 230, 240), pbar_bg, border_radius=10)
        if prog_ratio > 0:
            pbar_fill = pygame.Rect(pbar_bg.x, pbar_bg.y, max(12, int(pbar_bg.w * prog_ratio)), pbar_bg.h)
            pygame.draw.rect(screen, CLAP_COLOR, pbar_fill, border_radius=10)
        pygame.draw.rect(screen, INK, pbar_bg, width=2, border_radius=10)

        # Brief red border flash on MISS / WRONG
        if now < self._miss_flash_until:
            pygame.draw.rect(screen, FLASH_RED, (0, 56, SCREEN_WIDTH, SCREEN_HEIGHT - 56), width=8)

    # ------------------------------------------------------------------
    # 5. RESULT
    # ------------------------------------------------------------------
    def _render_result(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        self._draw_header_bar(screen, ctx, "結算統計")

        tl = ctx.timeline
        if tl is None:
            return
        tr = tl.judge_engine.tracker

        card = pygame.Rect(160, 100, 960, 535)
        self._draw_card(screen, card, WHITE, radius=24, shadow=8)

        status_title = f"{tl.chart.title} — 挑戰失敗（生命歸零）" if tr.is_dead else f"{tl.chart.title} — 過關結算"
        title_col = WRONG_COLOR if tr.is_dead else INK
        self._draw_text(screen, status_title, self.font_lg, title_col, 640, 146, center=True)
        draw_mascot(
            screen,
            260,
            240,
            now,
            WRONG_COLOR if tr.is_dead else PERFECT_COLOR,
            bpm=tl.chart.bpm,
            mood="miss" if tr.is_dead else "happy",
            scale=1.2,
        )

        self._draw_text(screen, "總分 SCORE", self.font_sm, MUTED_INK, 480, 200)
        self._draw_text(screen, f"{tr.score:,}", self.font_xl, CLAP_COLOR, 480, 224)

        self._draw_text(screen, "最大連擊 MAX COMBO", self.font_sm, MUTED_INK, 800, 200)
        self._draw_text(screen, f"{tr.max_combo}", self.font_xl, KNOCK_COLOR, 800, 224)

        pygame.draw.line(screen, (225, 228, 236), (210, 310), (1070, 310), 2)

        # Judgement counts
        stats = [
            ("PERFECT", tr.perfect_count, PERFECT_COLOR),
            ("GOOD", tr.good_count, GOOD_COLOR),
            ("WRONG", tr.wrong_count, WRONG_COLOR),
            ("MISS", tr.miss_count, MISS_COLOR),
        ]
        for i, (name, val, col) in enumerate(stats):
            bx = 215 + i * 220
            pill = pygame.Rect(bx, 336, 195, 86)
            self._draw_card(screen, pill, BG_PULSE_COLOR, radius=14, shadow=3, border_w=2)
            self._draw_text(screen, name, self.font_sm, col, pill.centerx, pill.y + 22, center=True)
            self._draw_text(screen, str(val), self.font_lg, INK, pill.centerx, pill.y + 56, center=True)

        # Per-type accuracy & mean timing delta (DESIGN.md §2.4)
        mean_ms = tr.mean_delta_ms
        if abs(mean_ms) < 0.5:
            bias_txt = "平均 0 ms（精準）"
        elif mean_ms > 0:
            bias_txt = f"平均 LATE {mean_ms:.1f} ms"
        else:
            bias_txt = f"平均 EARLY {abs(mean_ms):.1f} ms"

        self._draw_text(
            screen,
            f"拍手命中率：{tr.clap_accuracy * 100:.1f}%     •     敲擊命中率：{tr.knock_accuracy * 100:.1f}%     •     {bias_txt}",
            self.font_md,
            INK,
            640,
            470,
            center=True,
        )

        btn = pygame.Rect(450, 535, 380, 52)
        self._draw_card(screen, btn, CLAP_COLOR, radius=14, shadow=4, border_w=3)
        self._draw_text(screen, "按 Enter 或 Space 返回選歌", self.font_md, WHITE, btn.centerx, btn.centery, center=True)
