"""SQLite-backed user authentication (register/login) and per-song leaderboard storage.

Drop-in replacement for tempobeat/game/leaderboard.py (not yet wired into the repo).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from tempobeat.shared.score import ScoreReport, is_valid_username

DEFAULT_DB_PATH = Path.home() / ".tempobeat" / "tempobeat.db"

# scores.synced 的值（DESIGN §3.6）
SYNC_PENDING = 0   # 還沒送到伺服器
SYNC_DONE = 1      # 伺服器已收下
SYNC_NEVER = -1    # 不送：加入同步功能之前的舊成績，或是伺服器不會接受的資料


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

    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = path
        self._init_db()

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
            # 舊的資料庫沒有同步用的欄位。已經存在的成績會得到預設值，也就是不同步
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(scores)")}
            for name, definition in (
                ("uuid", "TEXT"),
                ("played_at", "TEXT"),
                ("synced", f"INTEGER NOT NULL DEFAULT {SYNC_NEVER}"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE scores ADD COLUMN {name} {definition}")

    def register_user(self, username: str, password: str) -> tuple[bool, str]:
        """註冊新帳號；回傳 (成功與否, 訊息)。"""
        clean_name = username.strip()
        if not clean_name:
            return False, "請輸入帳號名稱"
        if len(clean_name) > 16:
            return False, "帳號名稱最多 16 字元"
        if not is_valid_username(clean_name):
            return False, "帳號只能用英文、數字和底線"
        if len(password) < 3:
            return False, "密碼至少需要 3 個字元"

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
        """驗證帳號密碼；回傳 (成功與否, 訊息, 顯示名稱)。"""
        clean_name = username.strip()
        if not clean_name or not password:
            return False, "請輸入帳號與密碼", None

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
        """登錄成績到該曲目排行榜，回傳本次在該曲目的名次（1-based）。

        成績會標記成等待同步，由 score_sync.py 在背景送到伺服器。
        """
        now = datetime.now().astimezone()
        score_id = uuid4()
        clean_rate = round(float(hit_rate), 4)

        with closing(self._connect()) as conn, conn:
            user_row = conn.execute(
                "SELECT id, username FROM users WHERE username_key = ?",
                (username.strip().lower(),),
            ).fetchone()
            if user_row is None:
                return 1

            try:
                ScoreReport(
                    score_id, user_row["username"], chart_title,
                    int(score), clean_rate, int(stars), int(max_combo), now,
                )
                synced = SYNC_PENDING
            except ValueError:
                synced = SYNC_NEVER  # 例如以前註冊的中文帳號：只留在本機排行榜

            cur = conn.execute(
                """
                INSERT INTO scores (
                    user_id, chart_title, score, hit_rate, stars, max_combo, created_at,
                    uuid, played_at, synced
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_row["id"]), chart_title, int(score), clean_rate, int(stars), int(max_combo),
                    now.strftime("%Y-%m-%d %H:%M"), str(score_id), now.isoformat(), synced,
                ),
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

    def get_pending_reports(self, limit: int) -> list[ScoreReport]:
        """還沒送到伺服器的成績，先打的排前面。"""
        with closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT s.uuid, u.username, s.chart_title, s.score, s.hit_rate, s.stars, s.max_combo, s.played_at
                FROM scores s
                JOIN users u ON u.id = s.user_id
                WHERE s.synced = ?
                ORDER BY s.id
                LIMIT ?
                """,
                (SYNC_PENDING, int(limit)),
            ).fetchall()
        return [
            ScoreReport(
                id=UUID(r["uuid"]),
                username=r["username"],
                song=r["chart_title"],
                score=r["score"],
                hit_rate=r["hit_rate"],
                stars=r["stars"],
                max_combo=r["max_combo"],
                played_at=datetime.fromisoformat(r["played_at"]),
            )
            for r in rows
        ]

    def set_synced(self, score_id: UUID, synced: int) -> None:
        """記錄一筆成績的同步結果（SYNC_DONE 或 SYNC_NEVER）。"""
        with closing(self._connect()) as conn, conn:
            conn.execute("UPDATE scores SET synced = ? WHERE uuid = ?", (synced, str(score_id)))

    def get_top_scores(self, chart_title: str, limit: int = 5) -> list[LeaderboardEntry]:
        """取得指定曲目的前幾名排行榜。"""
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
