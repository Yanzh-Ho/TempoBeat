"""TempoBeat 正式啟動程式：啟動音訊 process，把分類結果送進遊戲。

    python -m tempobeat                      # 用預設麥克風
    python -m tempobeat --device "Seiren"    # 指定麥克風（編號或名稱的一部分）
    python -m tempobeat --keyboard           # 不開麥克風，只用鍵盤

鍵盤 F 拍手、J 敲擊隨時都能用；按 S 開關麥克風。麥克風或模型有問題時，遊戲會顯示原因，
仍然可以用鍵盤玩。成績會在背景送到 Pi 的中央排行榜，設定寫在 .env（見 deploy/laptop.env.example）；
沒有設定或連不上時只存在本機。.env 有設定 TEMPOBEAT_METRICS_PORT 時，另外提供 FPS 和事件延遲給
Pi 的監控。只想看畫面、跳過校正時，用 UI 預覽程式：python -m tempobeat.ui
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import pygame

from tempobeat.audio_link import AudioLink
from tempobeat.classifier.model import MODEL_PATH
from tempobeat.game.leaderboard import LeaderboardStore
from tempobeat.game.loop import GameContext, GameLoop, GameState, RendererProtocol
from tempobeat.game.metrics import GameMetrics, MetricsServer, load_metrics_port
from tempobeat.game.score_sync import ScoreSync, load_server_config
from tempobeat.ui.renderer import TempoBeatRenderer
from tempobeat.ui.theme import PANEL_BG, SCREEN_HEIGHT, SCREEN_WIDTH, WHITE, load_cjk_font

ROOT = Path(__file__).resolve().parents[1]
# 選歌畫面的順序：新手的歌排第一。沒列到的譜面排在後面。
CHART_ORDER = ("happy_birthday", "attention", "apt", "inmu_king")
# 校正完到音樂開始的倒數。有的譜面第一顆音符在 0.37 秒，沒有倒數會來不及打。
LEAD_IN_S = 3.0


def find_charts(charts_dir: Path) -> list[Path]:
    def order(path: Path) -> tuple[int, str]:
        known = path.stem in CHART_ORDER
        return (CHART_ORDER.index(path.stem) if known else len(CHART_ORDER), path.stem)

    return sorted(charts_dir.glob("*.json"), key=order)


class TempoBeatGame(GameLoop):
    """GameLoop 加上音訊 process 的狀態監看，以及音樂開始前的倒數。"""

    def __init__(self, *args, audio: AudioLink | None = None, **kwargs) -> None:
        kwargs.setdefault("play_music_fn", self._load_music_for_lead_in)
        super().__init__(*args, hit_queue=audio.hit_queue if audio else None, **kwargs)
        self.audio = audio
        self._music_pending = False

    def _load_music_for_lead_in(self, audio_path: Path) -> float:
        """先載入音樂，回傳倒數結束的時間當作 song_start；step() 到時才播放。"""
        pygame.mixer.music.load(str(audio_path))
        self._music_pending = True
        return time.monotonic() + LEAD_IN_S

    def _check_audio(self) -> None:
        error = self.audio.poll_error() if self.audio else None
        if error is not None:
            self.disable_mic()
            print(f"麥克風無法使用，請用鍵盤玩：{error}", file=sys.stderr)

    def _update_lead_in(self, now: float) -> None:
        timeline = self.ctx.timeline
        if not self._music_pending or self.ctx.state != GameState.PLAYING or self.ctx.paused or timeline is None:
            return
        # 暫停時 GameLoop 會把 song_start 往後移，所以倒數也會跟著暫停
        remaining = timeline.song_start - now
        self.ctx.countdown_sec = max(0.0, remaining)
        if remaining <= 0:
            self._music_pending = False
            pygame.mixer.music.play()
            timeline.start(time.monotonic())

    def step(self, pygame_events: list[pygame.event.Event], now: float | None = None) -> None:
        self._check_audio()
        self._update_lead_in(time.monotonic() if now is None else now)
        super().step(pygame_events, now=now)


class NoticeRenderer:
    """在原本的畫面下方加一行提示，顯示 UI 目前沒有畫出來的錯誤訊息。"""

    def __init__(self, inner: RendererProtocol, audio: AudioLink | None = None) -> None:
        self.inner = inner
        self.audio = audio
        self._font = load_cjk_font(17)
        self._cached: tuple[str, pygame.Surface] | None = None

    def message(self, ctx: GameContext) -> str | None:
        if ctx.state == GameState.PLAYING:
            return None  # 遊玩中不擋畫面
        if ctx.error_message:
            return ctx.error_message
        if ctx.state == GameState.CALIBRATION and ctx.calibration_retry_needed:
            return "有效的拍數太少，請再跟著節拍器拍一次"
        if self.audio and self.audio.error:
            return f"麥克風無法使用，請用鍵盤（F 拍手、J 敲擊）：{self.audio.error}"
        return None

    def _banner(self, text: str) -> pygame.Surface:
        if self._cached is None or self._cached[0] != text:
            line = " ".join(text.split())
            while self._font.size(line)[0] > SCREEN_WIDTH - 80:
                line = line[: len(line) * 9 // 10].rstrip("…") + "…"
            label = self._font.render(line, True, WHITE)
            banner = pygame.Surface((label.get_width() + 32, label.get_height() + 12))
            banner.fill(PANEL_BG)
            banner.blit(label, (16, 6))
            self._cached = (text, banner)
        return self._cached[1]

    def render(self, screen: pygame.Surface, ctx: GameContext) -> None:
        self.inner.render(screen, ctx)
        text = self.message(ctx)
        if text:
            banner = self._banner(text)
            screen.blit(banner, banner.get_rect(center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 36)))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m tempobeat", description="TempoBeat 節奏遊戲")
    parser.add_argument("--device", help="麥克風的編號或名稱的一部分（預設：系統的預設麥克風）")
    parser.add_argument("--model", type=Path, default=ROOT / MODEL_PATH, help="分類器模型檔")
    parser.add_argument("--keyboard", action="store_true", help="不開麥克風，只用鍵盤玩（F 拍手、J 敲擊）")
    args = parser.parse_args(argv)
    if args.device is not None and args.device.isdigit():
        args.device = int(args.device)
    return args


def start_score_sync(store: LeaderboardStore, env_path: Path = ROOT / ".env") -> ScoreSync | None:
    """啟動成績同步。沒有設定伺服器時回傳 None，遊戲照常執行。"""
    try:
        config = load_server_config(env_path)
    except (OSError, ValueError) as error:
        print(f"成績只存在本機，不會同步到中央排行榜：{error}", file=sys.stderr)
        return None
    sync = ScoreSync(store, config)
    sync.start()
    return sync


def start_metrics_server(metrics: GameMetrics, env_path: Path = ROOT / ".env") -> MetricsServer | None:
    """提供監控指標給 Pi。沒有設定 port 或 port 不能用時回傳 None，遊戲照常執行。"""
    try:
        port = load_metrics_port(env_path)
        if port is None:
            return None
        server = MetricsServer(metrics, port)
    except (OSError, ValueError) as error:
        print(f"監控看不到遊戲的 FPS 和事件延遲：{error}", file=sys.stderr)
        return None
    server.start()
    print(f"監控指標：http://localhost:{server.port}/metrics", file=sys.stderr)
    return server


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    audio = None if args.keyboard else AudioLink(args.model.resolve(), args.device)
    sync = None
    metrics = GameMetrics()
    metrics_server = None
    try:
        if audio:
            audio.start()  # 先啟動：載入模型要幾秒，正好和開視窗同時進行
        pygame.mixer.pre_init(44100, -16, 2, 512)
        pygame.init()
        pygame.key.stop_text_input()  # 登入畫面才需要文字輸入
        screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
        pygame.display.set_caption("TempoBeat")
        store = LeaderboardStore()
        sync = start_score_sync(store)
        metrics_server = start_metrics_server(metrics)
        game = TempoBeatGame(
            screen=screen,
            audio=audio,
            chart_paths=find_charts(ROOT / "charts"),
            music_dir=ROOT / "assets" / "music",
            renderer=NoticeRenderer(TempoBeatRenderer(), audio),
            require_auth=True,
            leaderboard_store=store,
            on_score_recorded=sync.notify if sync else None,
            metrics=metrics,
        )
        game.run()
    except KeyboardInterrupt:
        pass
    finally:
        if metrics_server:
            metrics_server.stop()
        if sync:
            sync.stop()
        if audio:
            audio.stop()
        pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
