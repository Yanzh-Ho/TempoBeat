"""成績同步：本機資料庫的同步欄位、背景執行緒，以及和伺服器之間的 HTTP。"""

from __future__ import annotations

import json
import socket
import sqlite3
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tempobeat.game import leaderboard
from tempobeat.game.leaderboard import LeaderboardStore
from tempobeat.game.score_sync import (
    TOKEN_KEY,
    URL_KEY,
    ScoreSync,
    ServerConfig,
    _connect_ipv4_first,
    load_server_config,
    post_report,
)

CONFIG = ServerConfig("http://pi.test", "secret")


@pytest.fixture
def store(tmp_path: Path) -> LeaderboardStore:
    store = LeaderboardStore(tmp_path / "scores.db")
    assert store.register_user("dio", "secret")[0]
    return store


def _record(store: LeaderboardStore, score: int = 1000, username: str = "dio", song: str = "APT.") -> int:
    return store.record_score(username, song, score=score, hit_rate=0.95, stars=3, max_combo=40)


def _pending_scores(store: LeaderboardStore) -> list[int]:
    return [report.score for report in store.get_pending_reports(100)]


class FakeServer:
    """記下送來的成績，並依序回應指定的狀態碼；用完之後都回 201。"""

    def __init__(self, *replies: int | Exception) -> None:
        self.replies = list(replies)
        self.received = []

    def __call__(self, config, report) -> int:
        self.received.append(report)
        reply = self.replies.pop(0) if self.replies else 201
        if isinstance(reply, Exception):
            raise reply
        return reply


# --- 本機資料庫 ----------------------------------------------------------------


def test_recorded_score_waits_to_be_synced(store: LeaderboardStore) -> None:
    _record(store, 100)
    _record(store, 200)
    first, second = store.get_pending_reports(100)
    assert (first.username, first.song, first.score, first.hit_rate) == ("dio", "APT.", 100, 0.95)
    assert first.id != second.id
    assert first.played_at.utcoffset() is not None
    # 重新讀取時 id 不變，伺服器才認得出重送的成績
    assert store.get_pending_reports(1) == [first]


def test_scores_from_before_sync_are_kept_but_never_uploaded(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, username_key TEXT NOT NULL UNIQUE,
                salt TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE scores (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, chart_title TEXT NOT NULL,
                score INTEGER NOT NULL, hit_rate REAL NOT NULL, stars INTEGER NOT NULL,
                max_combo INTEGER NOT NULL, created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES (1, 'dio', 'dio', '00', '00', '2026-12-19T12:00:00');
            INSERT INTO scores VALUES (1, 1, 'APT.', 500, 0.8, 2, 10, '2026-12-19 12:00');
            """
        )
    LeaderboardStore(path)
    store = LeaderboardStore(path)  # 第二次開啟時欄位已經存在
    assert [entry.score for entry in store.get_top_scores("APT.")] == [500]
    assert _pending_scores(store) == []
    assert _record(store, 900) == 1
    assert _pending_scores(store) == [900]


@pytest.mark.parametrize("name", ["中文", "a b", "dio!", "ｄｉｏ"])
def test_registration_rejects_names_the_server_would_refuse(store: LeaderboardStore, name: str) -> None:
    ok, message = store.register_user(name, "secret")
    assert not ok
    assert "英文" in message


def test_existing_account_with_unsupported_name_still_plays_locally(
    store: LeaderboardStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(leaderboard, "is_valid_username", lambda _name: True)
        assert store.register_user("小明", "secret")[0]
    assert store.login_user("小明", "secret")[0]
    assert _record(store, 700, username="小明") == 1
    assert [entry.username for entry in store.get_top_scores("APT.")] == ["小明"]
    assert _pending_scores(store) == []


# --- 同步的規則 ----------------------------------------------------------------


def test_accepted_scores_are_sent_once(store: LeaderboardStore) -> None:
    _record(store, 100)
    _record(store, 200)
    server = FakeServer(201, 200)  # 200：伺服器之前就收過了
    sync = ScoreSync(store, CONFIG, post=server)
    sync.sync_once()
    sync.sync_once()
    assert [report.score for report in server.received] == [100, 200]


@pytest.mark.parametrize("reply", [401, 429, 500, 502, 302, OSError("unreachable"), ValueError("not our server")])
def test_temporary_failure_keeps_scores_and_resends_the_same_id(store: LeaderboardStore, reply) -> None:
    _record(store, 100)
    _record(store, 200)
    server = FakeServer(reply)
    sync = ScoreSync(store, CONFIG, post=server)
    sync.sync_once()
    assert len(server.received) == 1  # 伺服器有問題時不要繼續送
    assert _pending_scores(store) == [100, 200]
    sync.sync_once()
    assert _pending_scores(store) == []
    assert server.received[0] == server.received[1]


@pytest.mark.parametrize("status", [413, 422])
def test_refused_score_does_not_block_the_next_one(store: LeaderboardStore, status: int) -> None:
    _record(store, 100)
    _record(store, 200)
    server = FakeServer(status)
    ScoreSync(store, CONFIG, post=server).sync_once()
    assert [report.score for report in server.received] == [100, 200]
    assert _pending_scores(store) == []
    assert len(store.get_top_scores("APT.")) == 2


def test_repeated_failure_is_printed_once_without_the_token(store: LeaderboardStore, capsys) -> None:
    _record(store)
    sync = ScoreSync(store, CONFIG, post=FakeServer(OSError("down"), OSError("down")))
    sync.sync_once()
    sync.sync_once()
    err = capsys.readouterr().err
    assert err.count("連不上") == 1
    assert "secret" not in err + repr(CONFIG)


# --- 背景執行緒 ----------------------------------------------------------------


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 10.0
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_thread_sends_leftovers_at_start_and_new_scores_when_notified(store: LeaderboardStore) -> None:
    _record(store, 100)
    server = FakeServer()
    sync = ScoreSync(store, CONFIG, post=server, retry_interval_s=3600)
    sync.start()
    try:
        _wait_until(lambda: _pending_scores(store) == [])
        _record(store, 200)
        sync.notify()
        _wait_until(lambda: len(server.received) == 2)
    finally:
        sync.stop()


def test_thread_retries_after_the_interval(store: LeaderboardStore) -> None:
    _record(store)
    sync = ScoreSync(store, CONFIG, post=FakeServer(OSError("down")), retry_interval_s=0.05)
    sync.start()
    try:
        _wait_until(lambda: _pending_scores(store) == [])
    finally:
        sync.stop()


def test_hanging_server_never_blocks_the_game(store: LeaderboardStore) -> None:
    release = threading.Event()
    entered = threading.Event()

    def hang(_config, _report) -> int:
        entered.set()
        release.wait(30)
        return 201

    _record(store, 100)
    sync = ScoreSync(store, CONFIG, post=hang)
    sync.start()
    try:
        assert entered.wait(10)
        # 網路卡住時沒有占用資料庫，主迴圈照樣能寫入成績；門檻放寬是因為測試機可能很忙
        start = time.monotonic()
        _record(store, 200)
        sync.notify()
        sync.stop()
        assert time.monotonic() - start < 3.0
    finally:
        release.set()


# --- HTTP ---------------------------------------------------------------------


@pytest.fixture
def http_server():
    """回應內容由測試指定的 HTTP 伺服器，requests 是收到的請求。"""

    class Handler(BaseHTTPRequestHandler):
        def _reply(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            server.requests.append((self.command, self.path, dict(self.headers), body))
            status, headers, content = server.reply
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        do_GET = do_POST = _reply

        def log_message(self, *args) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.requests = []
    server.reply = (201, {}, b'{"status": "created"}')
    server.config = ServerConfig(f"http://127.0.0.1:{server.server_port}", "secret")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_request_carries_the_token_and_the_report(store: LeaderboardStore, http_server) -> None:
    _record(store, 100)
    [report] = store.get_pending_reports(1)
    assert post_report(http_server.config, report) == 201
    [(method, path, headers, body)] = http_server.requests
    assert (method, path) == ("POST", "/api/scores")
    assert headers["Authorization"] == "Bearer secret"
    assert json.loads(body) == report.to_payload()


def test_error_status_is_returned(store: LeaderboardStore, http_server) -> None:
    _record(store)
    http_server.reply = (429, {}, b"")
    assert post_report(http_server.config, store.get_pending_reports(1)[0]) == 429


@pytest.mark.parametrize("content", [b"<html>Welcome to this hotspot</html>", b"{}", b"[]", b"\xff"])
def test_success_from_some_other_server_does_not_count(store: LeaderboardStore, http_server, content: bytes) -> None:
    _record(store, 100)
    http_server.reply = (200, {}, content)
    ScoreSync(store, http_server.config).sync_once()
    assert _pending_scores(store) == [100]


def test_redirect_is_not_followed(store: LeaderboardStore, http_server) -> None:
    """跟著轉址會把 token 送到別的主機。"""
    _record(store, 100)
    http_server.reply = (302, {"Location": f"{http_server.config.url}/login"}, b"")
    ScoreSync(store, http_server.config).sync_once()
    assert [path for _, path, _, _ in http_server.requests] == ["/api/scores"]
    assert _pending_scores(store) == [100]


def _resolve_to(monkeypatch: pytest.MonkeyPatch, *addresses: tuple) -> None:
    results = [(family, socket.SOCK_STREAM, 0, "", address) for family, address in addresses]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: list(results))


def test_ipv4_is_tried_before_ipv6(store: LeaderboardStore, http_server, monkeypatch: pytest.MonkeyPatch) -> None:
    """pi.local 的 IPv6 排在前面，但會被 Pi 的防火牆丟掉，先試它要等 5 秒。"""
    _record(store)
    port = http_server.server_port
    _resolve_to(
        monkeypatch,
        (socket.AF_INET6, ("2001:db8::1", port, 0, 0)),  # 文件專用的位址，連不到
        (socket.AF_INET, ("127.0.0.1", port)),
    )
    families = []
    real_socket = socket.socket

    class SpySocket(real_socket):
        def __init__(self, family=-1, *args, **kwargs) -> None:
            families.append(family)
            super().__init__(family, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", SpySocket)
    assert post_report(ServerConfig(f"http://pi.test:{port}", "secret"), store.get_pending_reports(1)[0]) == 201
    assert socket.AF_INET in families
    assert socket.AF_INET6 not in families
    assert http_server.requests[0][2]["Host"] == f"pi.test:{port}"


def test_ipv6_is_used_when_ipv4_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as listener, socket.socket() as unused:
        try:
            listener.bind(("::1", 0))
        except OSError:
            pytest.skip("這台機器沒有 IPv6")
        listener.listen()
        unused.bind(("127.0.0.1", 0))  # 沒有 listen，連線會被拒絕
        _resolve_to(
            monkeypatch,
            (socket.AF_INET6, listener.getsockname()),
            (socket.AF_INET, unused.getsockname()),
        )
        with _connect_ipv4_first("pi.test", 80, timeout=5.0) as connection:
            assert connection.family == socket.AF_INET6


# --- 設定 ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_server_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(URL_KEY, raising=False)
    monkeypatch.delenv(TOKEN_KEY, raising=False)


def test_config_is_read_from_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    # BOM、CRLF、註解、引號、結尾的斜線
    env.write_bytes(f"\ufeff{URL_KEY}=http://pi.local/\r\n# {TOKEN_KEY}=old\r\n{TOKEN_KEY}=\"a=b\"\r\n".encode())
    assert load_server_config(env) == ServerConfig("http://pi.local", "a=b")
    monkeypatch.setenv(URL_KEY, "http://10.0.0.5")
    assert load_server_config(env).url == "http://10.0.0.5"


@pytest.mark.parametrize(
    "content, complaint",
    [
        (None, URL_KEY),
        (f"{TOKEN_KEY}=secret", URL_KEY),
        (f"{URL_KEY}=http://pi.local\n{TOKEN_KEY}=", TOKEN_KEY),
        (f"{URL_KEY}=pi.local\n{TOKEN_KEY}=secret", "http://pi.local"),
        (f"{URL_KEY}=http://pi.local\n{TOKEN_KEY}=密碼", TOKEN_KEY),
    ],
)
def test_unusable_config_is_explained(tmp_path: Path, content: str | None, complaint: str) -> None:
    env = tmp_path / ".env"
    if content is not None:
        env.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=complaint) as error:
        load_server_config(env)
    assert "secret" not in str(error.value)
