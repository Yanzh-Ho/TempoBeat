"""遊戲的監控指標，由 Pi 的 Prometheus 來抓（DESIGN §3.6）。

主迴圈把幀數和事件延遲記在 GameMetrics；MetricsServer 在背景執行緒用 HTTP 提供
/metrics。沒有人來抓、Pi 沒開、port 被佔用，都不會影響遊戲。
"""

from __future__ import annotations

import os
import socketserver
import threading
from bisect import bisect_left
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from tempobeat.game.env_file import read_env
from tempobeat.shared.events import SoundLabel

PORT_KEY = "TEMPOBEAT_METRICS_PORT"
CLIENT_TIMEOUT_S = 5.0

# 延遲的分組上限（秒）。分類器要等 onset 後約 60–90 ms 的聲音，所以正常值在 100 ms 上下，那一帶分得最細
LATENCY_BUCKETS_S = (0.05, 0.07, 0.08, 0.09, 0.1, 0.11, 0.12, 0.13, 0.14, 0.15, 0.175, 0.2, 0.25, 0.3, 0.5, 1.0)


class GameMetrics:
    """遊戲主迴圈寫入、HTTP 執行緒讀取的計數器。寫入只是幾個加法，可以每一幀呼叫。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._frames = 0
        # 一開始就列出每個類型，Prometheus 才算得出第一次打擊的增加量。最後一格是超過所有上限的
        self._latency_counts = {label: [0] * (len(LATENCY_BUCKETS_S) + 1) for label in SoundLabel}
        self._latency_sums = dict.fromkeys(SoundLabel, 0.0)

    def count_frame(self) -> None:
        with self._lock:
            self._frames += 1

    def observe_latency(self, label: SoundLabel, seconds: float) -> None:
        """記錄一次麥克風打擊從 onset 到進入判定的時間。"""
        # 音效卡回報的時間有誤差。histogram 的總和不能變小，所以負數當作 0
        seconds = max(0.0, seconds)
        with self._lock:
            self._latency_counts[label][bisect_left(LATENCY_BUCKETS_S, seconds)] += 1
            self._latency_sums[label] += seconds

    def render(self) -> str:
        """Prometheus 的文字格式。"""
        with self._lock:
            frames = self._frames
            counts = {label: list(values) for label, values in self._latency_counts.items()}
            sums = dict(self._latency_sums)

        lines = [
            "# HELP tempobeat_frames_total Frames shown by the game loop.",
            "# TYPE tempobeat_frames_total counter",
            f"tempobeat_frames_total {frames}",
            "# HELP tempobeat_event_latency_seconds Time from a microphone onset until the game judges it.",
            "# TYPE tempobeat_event_latency_seconds histogram",
        ]
        name = "tempobeat_event_latency_seconds"
        for label, values in counts.items():
            sound = f'sound="{label.value}"'
            total = 0
            for limit, count in zip((*LATENCY_BUCKETS_S, "+Inf"), values, strict=True):
                total += count
                lines.append(f'{name}_bucket{{{sound},le="{limit}"}} {total}')
            lines.append(f"{name}_sum{{{sound}}} {sums[label]}")
            lines.append(f"{name}_count{{{sound}}} {total}")
        return "\n".join(lines) + "\n"


class _Server(socketserver.ThreadingTCPServer):
    # 不用 http.server.HTTPServer：它綁定 port 時會反查主機名稱，熱點沒有 DNS 時會卡住好幾秒
    daemon_threads = True
    # Windows 的 SO_REUSEADDR 會讓兩個程式同時綁定同一個 port，而且不會報錯
    allow_reuse_address = os.name != "nt"


class MetricsServer:
    """在背景執行緒提供 GET /metrics。port 不能用時，建立時就會丟出 OSError。"""

    def __init__(self, metrics: GameMetrics, port: int, host: str = "") -> None:
        class Handler(BaseHTTPRequestHandler):
            timeout = CLIENT_TIMEOUT_S

            def do_GET(self) -> None:
                if self.path.partition("?")[0] != "/metrics":
                    self.send_error(404)
                    return
                body = metrics.render().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass  # 每 5 秒抓一次，不要洗掉終端機的其他訊息

        self._server = _Server((host, port), Handler)
        self.port: int = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, name="metrics", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def load_metrics_port(env_path: Path) -> int | None:
    """從 .env 讀取 port。沒有設定時回傳 None，格式不對時丟出 ValueError。"""
    value = read_env(env_path, PORT_KEY)[PORT_KEY]
    if not value:
        return None
    if not (value.isascii() and value.isdigit() and 1 <= int(value) <= 65535):
        raise ValueError(f"{PORT_KEY} 要是 1–65535 的數字，現在是 {value!r}")
    return int(value)
