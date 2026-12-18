"""SQLite-backed user authentication (register/login) and per-song leaderboard storage.

Drop-in replacement for tempobeat/game/leaderboard.py (not yet wired into the repo).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path.home() / ".tempobeat" / "tempobeat.db"
DEFAULT_SERVER_CONFIG_PATH = Path.home() / ".tempobeat" / "server.json"


def _load_configured_server_url() -> str | None:
    env_url = os.environ.get("TEMPOBEAT_SERVER_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    if DEFAULT_SERVER_CONFIG_PATH.exists():
        try:
            data = json.loads(DEFAULT_SERVER_CONFIG_PATH.read_text(encoding="utf-8-sig"))
            url = str(data.get("server_url", "")).strip()
            if url:
                return url.rstrip("/")
        except (OSError, json.JSONDecodeError):
            pass
    return None


@dataclass(frozen=True)
class LeaderboardEntry:
    """單筆排行榜紀錄。"""

    username: str
    score: int
    hit_rate: float
    stars: int
    max_combo: int
    timestamp: str


def _hash_password(password: str, salt_hex: str) -> str:
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        100_000,
    )
    return dk.hex()


class LeaderboardStore:
    """使用 SQLite 管理帳號註冊、登入驗證與各曲目排行榜（~/.tempobeat/tempobeat.db）。"""

    def __init__(self, path: Path = DEFAULT_DB_PATH, server_url: str | None = None) -> None:
        self.path = path
        self.server_url = server_url.rstrip("/") if server_url else _load_configured_server_url()
        self._init_db()

    def _http_json(
        self,
        method: str,
        endpoint: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 2.0,
    ) -> tuple[int, dict[str, Any] | None]:
        if not self.server_url:
            return 0, None
        url = f"{self.server_url}{endpoint}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            try:
                err_data = json.loads(err.read().decode("utf-8"))
            except Exception:
                err_data = {"detail": str(err)}
            return err.code, err_data
        except Exception:
            return 0, None

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    username      TEXT NOT NULL,
                    username_key  TEXT NOT NULL UNIQUE,
                    salt          TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at    TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scores (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id     INTEGER NOT NULL,
                    chart_title TEXT NOT NULL,
                    score       INTEGER NOT NULL,
                    hit_rate    REAL NOT NULL,
                    stars       INTEGER NOT NULL,
                    max_combo   INTEGER NOT NULL,
                    created_at  TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_scores_chart_rank
                ON scores (chart_title, score DESC, hit_rate DESC, max_combo DESC);
                """
            )

    def register_user(self, username: str, password: str) -> tuple[bool, str]:
        """註冊新帳號；若有設定遠端伺服器則同步向伺服器註冊，失敗時退回本機 SQLite。"""
        clean_name = username.strip()
        if not clean_name:
            return False, "請輸入帳號名稱"
        if len(clean_name) > 16:
            return False, "帳號名稱最多 16 字元"
        if len(password) < 3:
            return False, "密碼至少需要 3 個字元"

        if self.server_url:
            status, data = self._http_json("POST", "/api/register", {"username": clean_name, "password": password})
            if status == 200 and data is not None:
                self._register_local_mirror(clean_name, password)
                return True, str(data.get("message", f"註冊成功！歡迎 {clean_name}"))
            if status == 400 and data is not None:
                return False, str(data.get("detail", "註冊失敗"))

        return self._register_local_mirror(clean_name, password)

    def _register_local_mirror(self, clean_name: str, password: str) -> tuple[bool, str]:
        salt_hex = secrets.token_hex(16)
        pw_hash = _hash_password(password, salt_hex)
        now_str = datetime.now().isoformat(timespec="seconds")

        try:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO users (username, username_key, salt, password_hash, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_name, clean_name.lower(), salt_hex, pw_hash, now_str),
                )
            return True, f"註冊成功！歡迎 {clean_name}"
        except sqlite3.IntegrityError:
            return False, "此帳號已被註冊"

    def login_user(self, username: str, password: str) -> tuple[bool, str, str | None]:
        """驗證帳號密碼；若有設定遠端伺服器則優先向伺服器驗證。"""
        clean_name = username.strip()
        if not clean_name or not password:
            return False, "請輸入帳號與密碼", None

        if self.server_url:
            status, data = self._http_json("POST", "/api/login", {"username": clean_name, "password": password})
            if status == 200 and data is not None:
                display_name = str(data.get("username") or clean_name)
                self._register_local_mirror(display_name, password)
                return True, str(data.get("message", f"登入成功！歡迎 {display_name}")), display_name
            if status == 401 and data is not None:
                return False, str(data.get("detail", "帳號或密碼錯誤")), None

        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT username, salt, password_hash FROM users WHERE username_key = ?",
                (clean_name.lower(),),
            ).fetchone()

        if row is None:
            return False, "找不到此帳號，請先註冊", None

        if not hmac.compare_digest(_hash_password(password, row["salt"]), row["password_hash"]):
            return False, "密碼錯誤", None

        return True, f"登入成功！歡迎 {row['username']}", str(row["username"])

    def record_score(
        self,
        username: str,
        chart_title: str,
        score: int,
        hit_rate: float,
        stars: int,
        max_combo: int,
    ) -> int:
        """登錄成績到本地 SQLite，並同步上傳至遠端 Web Server（若連線正常）。"""
        local_rank = self._record_score_local(username, chart_title, score, hit_rate, stars, max_combo)
        if self.server_url:
            status, data = self._http_json(
                "POST",
                "/api/scores",
                {
                    "username": username,
                    "chart_title": chart_title,
                    "score": int(score),
                    "hit_rate": round(float(hit_rate), 4),
                    "stars": int(stars),
                    "max_combo": int(max_combo),
                },
            )
            if status == 200 and data is not None and "rank" in data:
                return int(data["rank"])
        return local_rank

    def _record_score_local(
        self,
        username: str,
        chart_title: str,
        score: int,
        hit_rate: float,
        stars: int,
        max_combo: int,
    ) -> int:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        clean_rate = round(float(hit_rate), 4)

        with closing(self._connect()) as conn, conn:
            user_row = conn.execute(
                "SELECT id FROM users WHERE username_key = ?",
                (username.strip().lower(),),
            ).fetchone()
            if user_row is None:
                return 1

            cur = conn.execute(
                """
                INSERT INTO scores (user_id, chart_title, score, hit_rate, stars, max_combo, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (int(user_row["id"]), chart_title, int(score), clean_rate, int(stars), int(max_combo), now_str),
            )
            inserted_id = int(cur.lastrowid)

            rank_row = conn.execute(
                """
                SELECT COUNT(*) + 1 AS rk
                FROM scores
                WHERE chart_title = ?
                  AND (
                    score > ?
                    OR (score = ? AND hit_rate > ?)
                    OR (score = ? AND hit_rate = ? AND max_combo > ?)
                    OR (score = ? AND hit_rate = ? AND max_combo = ? AND id < ?)
                  )
                """,
                (
                    chart_title,
                    int(score),
                    int(score), clean_rate,
                    int(score), clean_rate, int(max_combo),
                    int(score), clean_rate, int(max_combo), inserted_id,
                ),
            ).fetchone()
            return int(rank_row["rk"]) if rank_row is not None else 1

    def get_top_scores(self, chart_title: str, limit: int = 5) -> list[LeaderboardEntry]:
        """取得指定曲目的前幾名排行榜（優先向遠端伺服器查詢）。"""
        if self.server_url:
            q = urllib.parse.urlencode({"chart": chart_title, "limit": int(limit)})
            status, data = self._http_json("GET", f"/api/scores?{q}")
            if status == 200 and data is not None and isinstance(data.get("entries"), list):
                return [
                    LeaderboardEntry(
                        username=str(item.get("username", "Unknown")),
                        score=int(item.get("score", 0)),
                        hit_rate=float(item.get("hit_rate", 0.0)),
                        stars=int(item.get("stars", 0)),
                        max_combo=int(item.get("max_combo", 0)),
                        timestamp=str(item.get("timestamp", "")),
                    )
                    for item in data["entries"]
                ]

        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT u.username, s.score, s.hit_rate, s.stars, s.max_combo, s.created_at
                FROM scores s
                JOIN users u ON u.id = s.user_id
                WHERE s.chart_title = ?
                ORDER BY s.score DESC, s.hit_rate DESC, s.max_combo DESC, s.id ASC
                LIMIT ?
                """,
                (chart_title, int(limit)),
            ).fetchall()

        return [
            LeaderboardEntry(
                username=str(r["username"]),
                score=int(r["score"]),
                hit_rate=float(r["hit_rate"]),
                stars=int(r["stars"]),
                max_combo=int(r["max_combo"]),
                timestamp=str(r["created_at"]),
            )
            for r in rows
        ]
