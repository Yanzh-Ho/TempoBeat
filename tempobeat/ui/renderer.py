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
from tempobeat.game.loop import (
    PAUSE_BUTTON_RECT,
    STAR_POP_START_SEC,
    STAR_POP_STEP_SEC,
    GameContext,
    GameState,
    compute_result_stars,
)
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
    PANEL_BG,
    PAST_SEC,
    PERFECT_COLOR,
    REJECT_COLOR,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    TEXT_PRIMARY,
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
        self._squished_balls: List[Tuple[int, int, float]] = []  # (x, y, start_t)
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

    def _draw_rivets(self, screen: pygame.Surface, rect: pygame.Rect, offset: int = 10) -> None:
        rivet_col = (108, 118, 140)
        for rx, ry in (
            (rect.x + offset, rect.y + offset),
            (rect.right - offset, rect.y + offset),
            (rect.x + offset, rect.bottom - offset),
            (rect.right - offset, rect.bottom - offset),
        ):
            pygame.draw.circle(screen, INK, (rx + 1, ry + 1), 3)
            pygame.draw.circle(screen, rivet_col, (rx, ry), 3)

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
        y -= font.get_height() // 20  # Noto Sans TC 的字身在行高中偏下，往上補回才會視覺置中
        rect = surf.get_rect(center=(x, y)) if center else surf.get_rect(topleft=(x, y))
        screen.blit(surf, rect)
        return rect

    def _draw_pause_button(self, screen: pygame.Surface, ctx: GameContext) -> None:
        """Top-right pause button [P / Esc], shared by the calibration and playing screens."""
        btn = PAUSE_BUTTON_RECT
        self._draw_card(screen, btn, KNOCK_COLOR if ctx.paused else PANEL_BG, radius=12, shadow=3, border_w=2)
        if ctx.paused:
            self._draw_text(screen, "▶ 繼續 [P]", self.font_sm, INK, btn.centerx, btn.centery, center=True)
        else:
            # 暫停圖示用畫的：多數字型（含 Noto Sans TC）沒有 U+23F8 這個字
            label = self._draw_text(screen, "暫停 [P]", self.font_sm, TEXT_PRIMARY, btn.centerx + 9, btn.centery, center=True)
            for bar_x in (label.x - 18, label.x - 11):
                pygame.draw.rect(screen, TEXT_PRIMARY, (bar_x, btn.centery - 6, 4, 12))

    def _draw_pause_modal(self, screen: pygame.Surface, options: List[Tuple[str, Color]]) -> None:
        """Dim the screen and list the pause options, one per line."""
        dim = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        dim.fill((10, 12, 18, 165))
        screen.blit(dim, (0, 0))
        modal = pygame.Rect(0, 0, 460, 146 + 48 * len(options))
        modal.center = (SCREEN_WIDTH // 2, SCREEN_HEIGHT // 2)
        self._draw_card(screen, modal, PANEL_BG, radius=22, shadow=8, border_w=3)
        self._draw_rivets(screen, modal, offset=14)
        self._draw_text(screen, "產線暫停 PAUSED", self.font_lg, KNOCK_COLOR, modal.centerx, modal.y + 54, center=True)
        pygame.draw.line(screen, LANE_DIVIDER, (modal.x + 32, modal.y + 92), (modal.right - 32, modal.y + 92), 2)
        for i, (text, color) in enumerate(options):
            self._draw_text(screen, text, self.font_md, color, modal.centerx, modal.y + 138 + 48 * i, center=True)

    @staticmethod
    def _mic_status(ctx: GameContext) -> str:
        if not ctx.mic_available:
            return "麥克風：無法使用"
        return f"麥克風：{'開' if ctx.mic_on else '關'} [S]"

    def render(self, screen: pygame.Surface, ctx: GameContext) -> None:
        now = time.monotonic()
        if ctx.state == GameState.TITLE:
            self._render_title(screen, ctx, now)
        elif ctx.state == GameState.AUTH:
            self._render_auth(screen, ctx, now)
        elif ctx.state == GameState.SONG_SELECT:
            self._render_song_select(screen, ctx, now)
        elif ctx.state == GameState.LEADERBOARD:
            self._render_leaderboard(screen, ctx, now)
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

        card = pygame.Rect(190, 110, 900, 490)
        self._draw_card(screen, card, PANEL_BG, radius=24, shadow=8, border_w=3)
        self._draw_rivets(screen, card, offset=16)

        draw_mascot(screen, 640, 235, now, CLAP_COLOR, bpm=100.0, mood="idle", scale=1.55)
        self._draw_text(screen, "TempoBeat", self.font_xl, TEXT_PRIMARY, 640, 340, center=True)
        self._draw_text(
            screen,
            "上軌夾球（拍手） × 下軌壓箱（拍桌）工廠節奏挑戰",
            self.font_md,
            MUTED_INK,
            640,
            395,
            center=True,
        )

        # Visual legend for Clap & Knock
        clap_pill = pygame.Rect(310, 440, 290, 62)
        self._draw_card(screen, clap_pill, TRACK_BG, radius=14, shadow=3, border_w=2)
        screen.blit(pygame.transform.smoothscale(self.sprites.clap_note, (44, 44)), (326, 449))
        self._draw_text(screen, "上軌：拍手（夾球）", self.font_md, TEXT_PRIMARY, 382, 458)

        knock_pill = pygame.Rect(680, 440, 290, 62)
        self._draw_card(screen, knock_pill, TRACK_BG, radius=14, shadow=3, border_w=2)
        screen.blit(pygame.transform.smoothscale(self.sprites.knock_note, (44, 44)), (696, 449))
        self._draw_text(screen, "下軌：拍桌（壓箱）", self.font_md, TEXT_PRIMARY, 752, 458)

        pulse = (math.sin(now * 4.0) + 1.0) * 0.5
        btn_col = CLAP_COLOR if pulse > 0.35 else (76, 126, 240)
        start_btn = pygame.Rect(450, 526, 380, 52)
        self._draw_card(screen, start_btn, btn_col, radius=14, shadow=4, border_w=3)
        self._draw_text(screen, "拍桌兩下或按 Enter 開始選歌", self.font_md, WHITE, start_btn.centerx, start_btn.centery, center=True)

        # ------------------------------------------------------------------
    # 1B. AUTH (LOGIN / REGISTER)
    # ------------------------------------------------------------------
    def _render_auth(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        card = pygame.Rect(370, 90, 540, 510)
        self._draw_card(screen, card, PANEL_BG, radius=22, shadow=8, border_w=3)
        self._draw_rivets(screen, card, offset=14)

        self._draw_text(screen, "TempoBeat 產線通行證", self.font_lg, TEXT_PRIMARY, card.centerx, 134, center=True)

        is_login = ctx.auth_mode != "register"
        login_tab = pygame.Rect(430, 178, 200, 44)
        reg_tab = pygame.Rect(650, 178, 200, 44)
        self._draw_card(screen, login_tab, CLAP_COLOR if is_login else TRACK_BG, radius=10, shadow=2, border_w=2)
        self._draw_text(screen, "登入 LOGIN", self.font_md, WHITE if is_login else MUTED_INK, login_tab.centerx, login_tab.centery, center=True)
        self._draw_card(screen, reg_tab, KNOCK_COLOR if not is_login else TRACK_BG, radius=10, shadow=2, border_w=2)
        self._draw_text(screen, "註冊 REGISTER", self.font_md, INK if not is_login else MUTED_INK, reg_tab.centerx, reg_tab.centery, center=True)

        blink = "_" if int(now * 2) % 2 == 0 else ""

        self._draw_text(screen, "帳號 Username", self.font_sm, MUTED_INK, 430, 242)
        u_box = pygame.Rect(430, 268, 420, 48)
        self._draw_card(screen, u_box, CARD_ALT if ctx.auth_focus == "username" else TRACK_BG, radius=10, shadow=2, border_w=3 if ctx.auth_focus == "username" else 2)
        if ctx.auth_focus == "username":
            pygame.draw.rect(screen, CLAP_COLOR, u_box, width=3, border_radius=10)
        u_disp = ctx.auth_username + (blink if ctx.auth_focus == "username" else "")
        self._draw_text(screen, u_disp or ("請輸入帳號..." if ctx.auth_focus != "username" else blink), self.font_md, TEXT_PRIMARY if ctx.auth_username else MUTED_INK, u_box.x + 16, u_box.y + 9)

        self._draw_text(screen, "密碼 Password", self.font_sm, MUTED_INK, 430, 332)
        p_box = pygame.Rect(430, 358, 420, 48)
        self._draw_card(screen, p_box, CARD_ALT if ctx.auth_focus == "password" else TRACK_BG, radius=10, shadow=2, border_w=3 if ctx.auth_focus == "password" else 2)
        if ctx.auth_focus == "password":
            pygame.draw.rect(screen, CLAP_COLOR, p_box, width=3, border_radius=10)
        # 密碼圓點用畫的：字型的「•」是全形，24 個字元會超出輸入框
        for i in range(len(ctx.auth_password)):
            pygame.draw.circle(screen, TEXT_PRIMARY, (p_box.x + 22 + i * 14, p_box.centery), 4)
        if ctx.auth_focus == "password":
            self._draw_text(screen, blink, self.font_md, TEXT_PRIMARY, p_box.x + 16 + len(ctx.auth_password) * 14, p_box.y + 9)
        elif not ctx.auth_password:
            self._draw_text(screen, "請輸入密碼（至少 3 碼）", self.font_md, MUTED_INK, p_box.x + 16, p_box.y + 9)

        sub_btn = pygame.Rect(430, 444, 240, 50)
        self._draw_card(screen, sub_btn, PERFECT_COLOR, radius=12, shadow=3, border_w=2)
        self._draw_text(screen, "確認登入 [Enter]" if is_login else "確認註冊 [Enter]", self.font_md, INK, sub_btn.centerx, sub_btn.centery, center=True)

        guest_btn = pygame.Rect(690, 444, 160, 50)
        self._draw_card(screen, guest_btn, TRACK_BG, radius=12, shadow=3, border_w=2)
        self._draw_text(screen, "訪客遊玩 [Esc]", self.font_sm, MUTED_INK, guest_btn.centerx, guest_btn.centery, center=True)

        if ctx.auth_message:
            msg_col = PERFECT_COLOR if ctx.auth_message_ok else WRONG_COLOR
            self._draw_text(screen, ctx.auth_message, self.font_sm, msg_col, card.centerx, 522, center=True)
        self._draw_text(screen, "Tab 切換欄位 • F1 切換登入/註冊", self.font_sm, MUTED_INK, card.centerx, 560, center=True)

    # ------------------------------------------------------------------
    # 2B. LEADERBOARD
    # ------------------------------------------------------------------
    def _render_leaderboard(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))
        card = pygame.Rect(190, 66, 900, 592)
        self._draw_card(screen, card, PANEL_BG, radius=24, shadow=8, border_w=3)
        self._draw_rivets(screen, card, offset=16)

        title_display = "生日快樂歌-入門" if ctx.leaderboard_title.strip().lower() == "happy birthday" else (ctx.leaderboard_title or "排行榜")
        self._draw_text(screen, f"工廠排行榜 — {title_display}", self.font_lg, KNOCK_COLOR, 640, 114, center=True)
        self._draw_text(screen, "拍手 / → 下一首 • 拍桌 / ← 上一首", self.font_sm, MUTED_INK, 640, 152, center=True)

        entries = ctx.leaderboard_entries
        if not entries:
            empty = pygame.Rect(270, 230, 740, 260)
            self._draw_card(screen, empty, TRACK_BG, radius=16, shadow=3, border_w=2)
            self._draw_text(screen, "目前還沒有這首歌的排行紀錄", self.font_md, TEXT_PRIMARY, empty.centerx, empty.centery - 16, center=True)
            self._draw_text(screen, "登入帳號並完成歌曲即可登上排行榜！", self.font_sm, MUTED_INK, empty.centerx, empty.centery + 22, center=True)
        else:
            rank_cols = [KNOCK_COLOR, (206, 214, 228), (218, 146, 86), TEXT_PRIMARY, MUTED_INK]
            for idx, entry in enumerate(entries[:5]):
                ry = 192 + idx * 74
                row = pygame.Rect(240, ry, 800, 62)
                is_me = ctx.current_user is not None and entry.username.lower() == ctx.current_user.lower()
                self._draw_card(screen, row, CARD_ALT if is_me else TRACK_BG, radius=12, shadow=3, border_w=2)
                rcol = rank_cols[min(idx, len(rank_cols) - 1)]
                self._draw_text(screen, f"#{idx + 1}", self.font_lg, rcol, row.x + 26, row.centery - 18)
                self._draw_text(screen, entry.username, self.font_md, TEXT_PRIMARY, row.x + 100, row.centery - 13)
                stars_txt = "★" * entry.stars + "☆" * max(0, 3 - entry.stars)
                self._draw_text(screen, stars_txt, self.font_md, KNOCK_COLOR, row.x + 360, row.centery - 13)
                self._draw_text(screen, f"{entry.hit_rate * 100:.1f}%", self.font_sm, PERFECT_COLOR, row.x + 490, row.centery - 10)
                self._draw_text(screen, f"{entry.score:,}", self.font_lg, CLAP_LIGHT, row.right - 26 - self.font_lg.size(f"{entry.score:,}")[0], row.centery - 18)

        back_btn = pygame.Rect(540, 588, 200, 46)
        self._draw_card(screen, back_btn, CLAP_COLOR, radius=12, shadow=3, border_w=2)
        self._draw_text(screen, "返回 [Esc / L]", self.font_md, WHITE, back_btn.centerx, back_btn.centery, center=True)

    # ------------------------------------------------------------------
    # 2. SONG_SELECT
    # ------------------------------------------------------------------
    def _render_song_select(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))

        # 左上角工廠黃黑斜紋警示銘牌（帶鉚釘與產線運轉中燈號）
        plate = pygame.Rect(54, 24, 290, 36)
        self._draw_card(screen, plate, INK, radius=8, shadow=3, border_w=2)
        hazard = pygame.Rect(plate.x + 5, plate.y + 5, 42, plate.h - 10)
        pygame.draw.rect(screen, KNOCK_COLOR, hazard, border_radius=5)
        for sx in range(hazard.x + 4, hazard.right - 2, 12):
            pygame.draw.line(screen, INK, (sx, hazard.bottom - 2), (sx + 8, hazard.y + 2), 4)
        pygame.draw.rect(screen, INK, hazard, width=2, border_radius=5)
        pygame.draw.circle(screen, PERFECT_COLOR, (plate.x + 60, plate.centery), 5)
        self._draw_text(screen, "產線運轉中 // 工廠作業線", self.font_sm, WHITE, plate.x + 73, plate.y + 8)
        for rx, ry in ((plate.x + 5, plate.y + 5), (plate.right - 6, plate.y + 5), (plate.x + 5, plate.bottom - 6), (plate.right - 6, plate.bottom - 6)):
            pygame.draw.circle(screen, (155, 165, 185), (rx, ry), 2)

        self._draw_text(screen, "TempoBeat", self.font_xl, TEXT_PRIMARY, 54, 70)

        user_label = f"玩家：{ctx.current_user}" if ctx.current_user else "訪客模式"
        acc_btn = pygame.Rect(740, 28, 188, 42)
        self._draw_card(screen, acc_btn, PANEL_BG, radius=10, shadow=3, border_w=2)
        self._draw_text(screen, f"{user_label} [A]", self.font_sm, TEXT_PRIMARY if ctx.current_user else MUTED_INK, acc_btn.centerx, acc_btn.centery, center=True)

        lb_btn = pygame.Rect(940, 28, 155, 42)
        self._draw_card(screen, lb_btn, KNOCK_COLOR, radius=10, shadow=3, border_w=2)
        self._draw_text(screen, "排行榜 [L]", self.font_sm, INK, lb_btn.centerx, lb_btn.centery, center=True)

        charts = ctx.available_charts
        if not charts:
            empty = pygame.Rect(240, 220, 800, 220)
            self._draw_card(screen, empty, PANEL_BG, radius=20, shadow=5)
            self._draw_text(screen, "找不到譜面檔案（請確認 charts/ 目錄）", self.font_md, WRONG_COLOR, empty.centerx, empty.centery, center=True)
            return

        selected_chart = self._get_chart_info(charts[ctx.selected_chart_index])
        cur_bpm = selected_chart.bpm if selected_chart else 100.0
        draw_mascot(screen, 1170, 74, now, CLAP_COLOR, bpm=cur_bpm, mood="idle", scale=0.95)

        count = len(charts)
        card_w = min(272, max(230, (1180 - (count - 1) * 20) // count))
        total_w = count * card_w + (count - 1) * 20
        start_x = (SCREEN_WIDTH - total_w) // 2

        diff_meta = {
            "happy birthday": ("EASY", "生日快樂歌-入門", 1, KNOCK_COLOR),
            "attention": ("NORMAL", "Attention", 2, CLAP_COLOR),
            "apt.": ("HARD", "APT.", 3, (168, 85, 247)),
            "inmu king": ("EXTREME", "INMU KING", 4, WRONG_COLOR),
        }
        fallback_tiers = [
            ("EASY", "簡單", 1, KNOCK_COLOR),
            ("NORMAL", "一般", 2, CLAP_COLOR),
            ("HARD", "困難", 3, (168, 85, 247)),
            ("EXTREME", "非常困難", 4, WRONG_COLOR),
        ]

        for idx, path in enumerate(charts):
            chart = self._get_chart_info(path)
            selected = idx == ctx.selected_chart_index
            title = chart.title if chart else path.stem
            tier_key = title.strip().lower()
            diff_sub, diff_label, stars, accent = diff_meta.get(
                tier_key, fallback_tiers[idx % len(fallback_tiers)]
            )

            rect = pygame.Rect(start_x + idx * (card_w + 20), 154 - (10 if selected else 0), card_w, 445)
            self._draw_card(screen, rect, CARD_ALT if selected else PANEL_BG, radius=20, shadow=8 if selected else 4)
            self._draw_rivets(screen, rect, offset=12)

            strip = pygame.Rect(rect.x + 24, rect.y + 18, rect.w - 48, 9)
            pygame.draw.rect(screen, accent, strip, border_radius=5)
            pygame.draw.rect(screen, INK, strip, width=2, border_radius=5)

            icon = self.sprites.clap_note if idx % 2 == 0 else self.sprites.knock_note
            screen.blit(pygame.transform.smoothscale(icon, (56, 56)), (rect.centerx - 28, rect.y + 84))

            bpm_txt = f"節奏速度：{int(round(chart.bpm))} BPM" if chart else "-- BPM"

            title_font = self.font_md if len(diff_label) > 7 else self.font_lg
            self._draw_text(screen, diff_label, title_font, TEXT_PRIMARY, rect.centerx, rect.y + 184, center=True)

            pygame.draw.line(screen, LANE_DIVIDER, (rect.x + 22, rect.y + 244), (rect.right - 22, rect.y + 244), 2)
            self._draw_text(screen, bpm_txt, self.font_md, TEXT_PRIMARY, rect.centerx, rect.y + 296, center=True)

            btn = pygame.Rect(rect.x + 28, rect.bottom - 68, rect.w - 56, 46)
            self._draw_card(screen, btn, accent if selected else TRACK_BG, radius=12, shadow=3, border_w=2)
            txt_col = INK if (selected and accent == KNOCK_COLOR) else TEXT_PRIMARY
            self._draw_text(screen, "▶ 拍桌兩下開始" if selected else "拍手 → / ← 拍桌", self.font_md, txt_col, btn.centerx, btn.centery, center=True)

        hint = f"← → 選歌 • Enter 開始 • 遊玩時可按 F 拍手、J 拍桌 • {self._mic_status(ctx)}"
        self._draw_text(screen, hint, self.font_sm, KNOCK_COLOR, SCREEN_WIDTH // 2, 632, center=True)

    # ------------------------------------------------------------------
    # 3. CALIBRATION
    # ------------------------------------------------------------------
    def _render_calibration(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))

        cal = ctx.calibration
        if cal is None:
            return
        if ctx.paused and ctx.paused_at is not None:
            now = ctx.paused_at  # 暫停時節拍器畫面停住

        beat_idx = cal.get_current_beat_index(now)
        beat_prog = ((now - (cal.start_time or now)) / cal.beat_interval) % 1.0
        is_flash = beat_prog < 0.22

        card = pygame.Rect(210, 120, 860, 500)
        self._draw_card(screen, card, WHITE, radius=24, shadow=8)

        self._draw_text(screen, "請跟著節拍器穩定拍手或敲擊", self.font_lg, INK, 640, 175, center=True)
        self._draw_text(screen, f"也可以按 F 或 J • {self._mic_status(ctx)}", self.font_md, CLAP_COLOR, 640, 216, center=True)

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

        self._draw_pause_button(screen, ctx)
        if ctx.paused:
            self._draw_pause_modal(
                screen,
                [
                    ("繼續校正：按 [P] 或 [Esc]（或點右上角）", TEXT_PRIMARY),
                    ("重新校正：按 [R]", CLAP_LIGHT),
                    ("返回選歌：按 [Q] / [Enter]", MUTED_INK),
                    ("回到主畫面並登出：按 [M]", MUTED_INK),
                ],
            )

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
                    self._squished_balls.append((JUDGE_X, CLAP_LANE_Y - 10, now))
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

        # Subtle background pulse on beat (freeze time when paused)
        render_now = ctx.paused_at if (ctx.paused and ctx.paused_at is not None) else now
        song_t = tl.get_song_time(render_now)
        beat_sec = 60.0 / max(1.0, tl.chart.bpm)
        beat_phase = (song_t / beat_sec) % 1.0
        if beat_phase < 0.16:
            screen.fill(BG_PULSE_COLOR)
        else:
            screen.blit(self.sprites.bg_plain, (0, 0))

        # Top HUD: Score, Combo, Mascot (HP removed — score-only mode)
        tracker = tl.judge_engine.tracker
        hud_left = pygame.Rect(TRACK_LEFT, 24, 290, 82)
        self._draw_card(screen, hud_left, PANEL_BG, radius=14, shadow=4)
        self._draw_rivets(screen, hud_left, offset=8)
        self._draw_text(screen, "SCORE", self.font_sm, MUTED_INK, TRACK_LEFT + 22, 34)
        self._draw_text(screen, f"{tracker.score:,}", self.font_lg, TEXT_PRIMARY, TRACK_LEFT + 22, 58)

        combo_scale = 1.18 if now < self._combo_pulse_until else 1.0
        hud_mid = pygame.Rect(TRACK_LEFT + 312, 24, 210, 82)
        self._draw_card(screen, hud_mid, PANEL_BG, radius=14, shadow=4)
        self._draw_rivets(screen, hud_mid, offset=8)
        self._draw_text(screen, "COMBO", self.font_sm, MUTED_INK, hud_mid.centerx, 40, center=True)
        combo_col = KNOCK_COLOR if tracker.combo >= 10 else TEXT_PRIMARY
        combo_surf = self.font_lg.render(f"{tracker.combo}", True, combo_col)
        if combo_scale != 1.0:
            cw, ch = combo_surf.get_size()
            combo_surf = pygame.transform.smoothscale(combo_surf, (int(cw * combo_scale), int(ch * combo_scale)))
        screen.blit(combo_surf, combo_surf.get_rect(center=(hud_mid.centerx, 74)))

        draw_mascot(screen, TRACK_LEFT + 605, 64, now, CLAP_COLOR, bpm=tl.chart.bpm, mood=self._mascot_mood, scale=0.88)

        # Microphone status, left of the pause button
        mic_box = pygame.Rect(926, 24, 160, 46)
        self._draw_card(screen, mic_box, PANEL_BG, radius=12, shadow=3, border_w=2)
        mic_col = TEXT_PRIMARY if ctx.mic_on else WRONG_COLOR
        self._draw_text(screen, self._mic_status(ctx), self.font_sm, mic_col, mic_box.centerx, mic_box.centery, center=True)

        self._draw_pause_button(screen, ctx)

        # Overhead factory steel gantry beam for the robotic claw
        gantry = pygame.Rect(TRACK_LEFT, 134, TRACK_WIDTH, 16)
        pygame.draw.rect(screen, (78, 86, 108), gantry, border_radius=6)
        pygame.draw.rect(screen, INK, gantry, width=2, border_radius=6)
        for bx in range(TRACK_LEFT + 28, TRACK_RIGHT - 20, 90):
            pygame.draw.circle(screen, (180, 188, 206), (bx, gantry.centery), 3)

        # Two horizontal factory conveyor belts (upper = CLAP grab ball, lower = KNOCK crush box)
        scroll = int((song_t * 280) % 48)
        for lane_y, lane_col, label_txt, sub_txt, key_txt in (
            (CLAP_LANE_Y, CLAP_COLOR, "夾球", "拍手", "F"),
            (KNOCK_LANE_Y, KNOCK_COLOR, "壓箱", "拍桌", "J"),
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
            self._draw_text(screen, f"{sub_txt} [{key_txt}]", self.font_sm, tcol, tag.centerx, tag.centery + 14, center=True)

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
        visible = tl.get_visible_notes(render_now, lookahead_sec=LOOKAHEAD_SEC, past_sec=PAST_SEC)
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
        pygame.draw.rect(screen, (90, 98, 120), (JUDGE_X - 7, 150, 14, max(12, claw_y - 150)))
        pygame.draw.rect(screen, INK, (JUDGE_X - 7, 150, 14, max(12, claw_y - 150)), width=2)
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

        # Squished toy ball pinched inside the robotic claw on CLAP hit
        active_squished: List[Tuple[int, int, float]] = []
        for bx, by, b_start in self._squished_balls:
            age = now - b_start
            if age < 0.26:
                prog = age / 0.26
                lift = int(-18 * math.sin(prog * math.pi))
                screen.blit(self.sprites.squished_ball, self.sprites.squished_ball.get_rect(center=(bx, by + lift)))
                active_squished.append((bx, by, b_start))
        self._squished_balls = active_squished

        # Squashed cardboard box flying out after hydraulic press slam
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
            self._draw_text(screen, f"準備倒數 {cd_num}", self.font_lg, INK, cd_box.centerx, cd_box.centery - 10, center=True)
            ready_txt = "雙手就位：準備拍手 / 拍桌" if ctx.mic_on else "準備按鍵：F 拍手 / J 拍桌"
            self._draw_text(screen, ready_txt, self.font_sm, INK, cd_box.centerx, cd_box.centery + 24, center=True)

        # Bottom full-width song progress bar (detection box removed)
        judged_cnt = sum(tl.judge_engine.judged)
        total_cnt = max(1, len(tl.chart.notes))
        prog_ratio = judged_cnt / total_cnt
        self._draw_text(
            screen,
            f"進度：{judged_cnt} / {total_cnt} 顆 ({int(prog_ratio * 100)}%) • offset: {ctx.audio_offset * 1000:+.0f} ms",
            self.font_sm,
            MUTED_INK,
            TRACK_LEFT,
            548,
        )
        pbar_bg = pygame.Rect(TRACK_LEFT, 578, TRACK_WIDTH, 22)
        pygame.draw.rect(screen, TRACK_BG, pbar_bg, border_radius=10)
        if prog_ratio > 0:
            pbar_fill = pygame.Rect(pbar_bg.x, pbar_bg.y, max(12, int(pbar_bg.w * prog_ratio)), pbar_bg.h)
            pygame.draw.rect(screen, CLAP_COLOR, pbar_fill, border_radius=10)
        pygame.draw.rect(screen, INK, pbar_bg, width=2, border_radius=10)

        # Brief red border flash on MISS / WRONG
        if now < self._miss_flash_until:
            pygame.draw.rect(screen, FLASH_RED, (0, 0, SCREEN_WIDTH, SCREEN_HEIGHT), width=8)

        # Pause modal overlay
        if ctx.paused:
            self._draw_pause_modal(
                screen,
                [
                    ("繼續遊戲：按 [P] 或 [Esc]（或點右上角）", TEXT_PRIMARY),
                    ("重新開始：按 [R]", CLAP_LIGHT),
                    ("返回選歌：按 [Q] / [Enter]", MUTED_INK),
                ],
            )

    # ------------------------------------------------------------------
    # 5. RESULT
    # ------------------------------------------------------------------
    def _draw_star(
        self,
        screen: pygame.Surface,
        cx: int,
        cy: int,
        outer_r: float,
        fill: Color,
        border: Color,
        border_w: int = 3,
    ) -> None:
        inner_r = outer_r * 0.45
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            r = outer_r if i % 2 == 0 else inner_r
            pts.append((int(cx + math.cos(ang) * r), int(cy + math.sin(ang) * r)))
        pygame.draw.polygon(screen, fill, pts)
        pygame.draw.polygon(screen, border, pts, width=border_w)

    def _render_result(self, screen: pygame.Surface, ctx: GameContext, now: float) -> None:
        screen.blit(self.sprites.bg_plain, (0, 0))

        tl = ctx.timeline
        if tl is None:
            return
        tr = tl.judge_engine.tracker

        card = pygame.Rect(160, 68, 960, 580)
        self._draw_card(screen, card, PANEL_BG, radius=24, shadow=8)
        self._draw_rivets(screen, card, offset=16)

        total_judged = tr.perfect_count + tr.good_count + tr.wrong_count + tr.miss_count
        hit_rate = (tr.perfect_count + tr.good_count) / max(1, total_judged)
        stars_earned = compute_result_stars(hit_rate)
        status_title = "作業待加強 — 結算報告" if hit_rate < 0.50 else "工廠作業完成 — 過關結算"
        title_col = WRONG_COLOR if hit_rate < 0.50 else TEXT_PRIMARY
        self._draw_text(screen, status_title, self.font_lg, title_col, 640, 110, center=True)

        # 3-star rating row with staggered pop-in animation
        res_elapsed = (now - ctx.result_entered_at) if ctx.result_entered_at is not None else 99.0
        for s_idx in range(3):
            sx = 568 + s_idx * 72
            sy = 160
            self._draw_star(screen, sx, sy, 23, TRACK_BG, LANE_DIVIDER, border_w=2)
            pop_at = STAR_POP_START_SEC + s_idx * STAR_POP_STEP_SEC
            if s_idx < stars_earned and res_elapsed >= pop_at:
                prog = min(1.0, (res_elapsed - pop_at) / 0.22)
                scale = 0.35 + 0.65 * _ease_out_back(prog)
                self._draw_star(screen, sx, sy, 23 * scale, KNOCK_COLOR, INK, border_w=3)
        self._draw_text(
            screen,
            "≥90% 3星 • ≥70% 2星 • ≥50% 1星",
            self.font_sm,
            MUTED_INK,
            930,
            160,
            center=True,
        )

        if hit_rate < 0.50:
            res_sprite = self.sprites.mascot_cry
            res_pos = (290, 260)
        elif hit_rate >= 0.80:
            res_sprite = self.sprites.mascot_cheer
            bounce = int(-7 * abs(math.sin(now * 6.0)))
            res_pos = (290, 242 + bounce)
        else:
            res_sprite = self.sprites.mascot_normal
            res_pos = (290, 244)

        if res_sprite is not None:
            screen.blit(res_sprite, res_sprite.get_rect(center=res_pos))
        else:
            draw_mascot(
                screen,
                290,
                250,
                now,
                WRONG_COLOR if hit_rate < 0.50 else PERFECT_COLOR,
                bpm=tl.chart.bpm,
                mood="miss" if hit_rate < 0.50 else "happy",
                scale=1.2,
            )

        self._draw_text(screen, "總分 SCORE", self.font_sm, MUTED_INK, 480, 214)
        self._draw_text(screen, f"{tr.score:,}", self.font_xl, CLAP_COLOR, 480, 238)

        self._draw_text(screen, "最大連擊 MAX COMBO", self.font_sm, MUTED_INK, 800, 214)
        self._draw_text(screen, f"{tr.max_combo}", self.font_xl, KNOCK_COLOR, 800, 238)

        pygame.draw.line(screen, LANE_DIVIDER, (210, 322), (1070, 322), 2)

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
            self._draw_card(screen, pill, TRACK_BG, radius=14, shadow=3, border_w=2)
            self._draw_text(screen, name, self.font_sm, col, pill.centerx, pill.y + 22, center=True)
            self._draw_text(screen, str(val), self.font_lg, TEXT_PRIMARY, pill.centerx, pill.y + 56, center=True)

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
            f"拍手命中率：{tr.clap_accuracy * 100:.1f}% • 拍桌命中率：{tr.knock_accuracy * 100:.1f}% • {bias_txt}",
            self.font_md,
            TEXT_PRIMARY,
            640,
            470,
            center=True,
        )

        rank_msg = (
            f"已登錄排行榜（{ctx.current_user}）第 {ctx.last_rank} 名 • 按 [L] 查看排行"
            if ctx.current_user and ctx.last_rank
            else "訪客模式（登入可登錄排行榜） • 按 [L] 查看排行"
        )
        self._draw_text(screen, rank_msg, self.font_sm, KNOCK_COLOR if ctx.last_rank else MUTED_INK, 640, 504, center=True)

        btn = pygame.Rect(450, 540, 380, 52)
        self._draw_card(screen, btn, CLAP_COLOR, radius=14, shadow=4, border_w=3)
        self._draw_text(screen, "拍桌兩下或按 Enter 返回選歌", self.font_md, WHITE, btn.centerx, btn.centery, center=True)
