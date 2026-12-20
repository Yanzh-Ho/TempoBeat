"""把本機成績送到 Pi 的中央排行榜（DESIGN §3.6）。

成績先寫進本機的 SQLite，再由這裡的背景執行緒送出。網路再慢、伺服器沒開，都不會影響遊戲：
送不出去的成績留在本機，每 30 秒或下一次結算時再試。

伺服器的 API 和各個回應碼的意思見 server/README.md。
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from tempobeat.game.leaderboard import SYNC_DONE, SYNC_NEVER, LeaderboardStore
from tempobeat.shared.score import ScoreReport

RETRY_INTERVAL_S = 30.0
REQUEST_TIMEOUT_S = 5.0
BATCH_SIZE = 20  # Nginx 的 rate limit 一次最多讓約 20 筆通過

URL_KEY = "TEMPOBEAT_SERVER_URL"
TOKEN_KEY = "TEMPOBEAT_API_TOKEN"


@dataclass(frozen=True)
class ServerConfig:
    url: str
    token: str = field(repr=False)  # 不要出現在錯誤訊息或 log 裡


def load_server_config(env_path: Path) -> ServerConfig:
    """從 .env 讀取伺服器位址和 token，環境變數優先。缺少或格式不對時丟出 ValueError。"""
    values: dict[str, str] = {}
    if env_path.is_file():
        # utf-8-sig：Windows 的記事本可能會在檔案開頭加上 BOM
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip().strip("\"'")
    for key in (URL_KEY, TOKEN_KEY):
        values[key] = os.environ.get(key, "").strip() or values.get(key, "")

    missing = [key for key in (URL_KEY, TOKEN_KEY) if not values[key]]
    if missing:
        raise ValueError(f".env 沒有設定 {'、'.join(missing)}")
    url = values[URL_KEY].rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{URL_KEY} 要像 http://pi.local，現在是 {url!r}")
    token = values[TOKEN_KEY]
    if not (token.isascii() and token.isprintable()):
        raise ValueError(f"{TOKEN_KEY} 有不能使用的字元")
    return ServerConfig(url, token)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟著轉址，否則 token 會一起送到別的主機（例如熱點的登入頁）。"""

    def redirect_request(self, *args, **kwargs) -> None:
        return None


def _connect_ipv4_first(host: str, port: int, timeout: float | None) -> socket.socket:
    """依序嘗試主機的每個位址，IPv4 排前面。

    pi.local 會同時查到 IPv6 和 IPv4，而 Pi 的防火牆會丟掉從公開 IPv6 來的連線。
    照系統的順序先試 IPv6 的話，每筆成績都要先等到逾時。
    """
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses.sort(key=lambda address: address[0] != socket.AF_INET)
    last_error: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(timeout)
            sock.connect(address)
            return sock
        except OSError as error:
            sock.close()
            last_error = error
    raise last_error or OSError(f"找不到 {host} 的位址")


class _IPv4FirstConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = _connect_ipv4_first(self.host, self.port, self.timeout)


class _IPv4FirstHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_IPv4FirstConnection, request)


# ProxyHandler({})：Pi 在同一個熱點上，不經過系統設定的 proxy
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect, _IPv4FirstHandler)


def post_report(config: ServerConfig, report: ScoreReport) -> int:
    """送出一筆成績，回傳 HTTP 狀態碼。連不上或回應不是來自成績 API 時丟出例外。"""
    request = urllib.request.Request(
        f"{config.url}/api/scores",
        data=json.dumps(report.to_payload()).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {config.token}"},
        method="POST",
    )
    try:
        with _opener.open(request, timeout=REQUEST_TIMEOUT_S) as response:
            # 別的伺服器也可能回 200。沒有確認就標記成已同步的話，這筆成績就不會再送了
            body = json.loads(response.read(4096))
            if not isinstance(body, dict) or body.get("status") not in ("created", "duplicate"):
                raise ValueError("回應不是來自成績 API")
            return response.status
    except urllib.error.HTTPError as error:
        with error:
            return error.code


class ScoreSync:
    """在背景執行緒裡把等待同步的成績送到伺服器。"""

    def __init__(
        self,
        store: LeaderboardStore,
        config: ServerConfig,
        post: Callable[[ServerConfig, ScoreReport], int] = post_report,
        retry_interval_s: float = RETRY_INTERVAL_S,
    ) -> None:
        self._store = store
        self._config = config
        self._post = post
        self._retry_interval_s = retry_interval_s
        self._wake = threading.Event()
        self._stopping = threading.Event()
        # daemon：關閉遊戲時不等網路。沒送完的成績下次啟動會再送，伺服器用 id 去除重複
        self._thread = threading.Thread(target=self._run, name="score-sync", daemon=True)
        self._last_status: str | None = None

    def start(self) -> None:
        self._thread.start()

    def notify(self) -> None:
        """有新成績了，馬上同步。不會等待，可以在遊戲主迴圈裡呼叫。"""
        self._wake.set()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=0.5)

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()  # 要在讀取成績之前清掉，才不會漏掉同步途中的通知
            try:
                self.sync_once()
            except sqlite3.Error as error:
                self._report_status(f"無法讀寫本機成績：{error}")
            self._wake.wait(self._retry_interval_s)

    def sync_once(self) -> None:
        """送出等待同步的成績。遇到暫時的問題就停下來，剩下的留到下一次。"""
        for report in self._store.get_pending_reports(BATCH_SIZE):
            if self._stopping.is_set():
                return
            try:
                status = self._post(self._config, report)
            except (OSError, http.client.HTTPException, ValueError) as error:
                self._report_status(f"連不上 {self._config.url}，稍後重試：{error}")
                return
            if status in (200, 201):
                self._store.set_synced(report.id, SYNC_DONE)
                self._report_status("已送到中央排行榜")
            elif status in (413, 422):
                # 資料不符合格式，重送也不會成功。跳過它，不要擋住後面的成績
                self._store.set_synced(report.id, SYNC_NEVER)
                self._report_status(f"伺服器不接受這筆成績，不再重送（HTTP {status}，id {report.id}）")
            elif status == 401:
                self._report_status(f"token 錯誤，請檢查 .env 的 {TOKEN_KEY}")
                return
            else:
                self._report_status(f"伺服器暫時無法處理，稍後重試（HTTP {status}）")
                return

    def _report_status(self, message: str) -> None:
        """只在狀態改變時印出，避免斷線時每 30 秒印一次。"""
        if message != self._last_status:
            self._last_status = message
            print(f"成績同步：{message}", file=sys.stderr)
