"""中央排行榜的成績 API（DESIGN §3.6）。在 Pi 的容器裡執行，由 Nginx 轉送 /api/ 過來。

    POST /api/scores                  收一筆成績，要帶 Bearer token
    GET  /api/songs                   有成績的歌曲
    GET  /api/leaderboard?song=...    一首歌的前幾名
    GET  /api/health                  給 Docker 的 healthcheck 用

請求和回應的格式見 server/README.md。
"""

from __future__ import annotations

import hmac
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

DEFAULT_DB_PATH = "/var/lib/tempobeat/leaderboard.db"

# 同分時依序比命中率、combo、先打出來的人，和遊戲的本機排行榜一致。
_SCHEMA = """
CREATE TABLE IF NOT EXISTS scores (
    id        TEXT PRIMARY KEY,
    username  TEXT NOT NULL,
    song      TEXT NOT NULL,
    score     INTEGER NOT NULL,
    hit_rate  REAL NOT NULL,
    stars     INTEGER NOT NULL,
    max_combo INTEGER NOT NULL,
    played_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scores_song_rank
ON scores (song, score DESC, hit_rate DESC, max_combo DESC, played_at);
"""

SongTitle = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[^\x00-\x1f\x7f]+$")]


class ScoreIn(BaseModel):
    """遊戲送來的一筆成績。多出來的欄位（例如密碼）會被拒絕。"""

    model_config = ConfigDict(extra="forbid")

    id: UUID  # 遊戲端產生，用來去除重送的成績
    username: Annotated[str, Field(pattern=r"^[A-Za-z0-9_]{1,16}$")]
    song: SongTitle
    score: Annotated[int, Field(strict=True, ge=0, le=10_000_000)]
    hit_rate: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
    stars: Annotated[int, Field(strict=True, ge=0, le=3)]
    max_combo: Annotated[int, Field(strict=True, ge=0, le=100_000)]
    played_at: AwareDatetime


def create_app(db_path: Path, token: str) -> FastAPI:
    if not token:
        raise RuntimeError("TEMPOBEAT_API_TOKEN 是空的")

    @contextmanager
    def connect() -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    with connect() as conn:
        conn.executescript(_SCHEMA)

    def require_token(authorization: Annotated[str, Header()] = "") -> None:
        expected = f"Bearer {token}".encode()
        if not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "token 錯誤", {"WWW-Authenticate": "Bearer"})

    # 不提供 /docs：它會從外部 CDN 載入檔案，熱點上不一定連得到
    app = FastAPI(title="TempoBeat scores", openapi_url=None)

    @app.exception_handler(RequestValidationError)
    def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # 預設的格式會附上原本的輸入；輸入是 NaN 時無法轉成 JSON，會變成 500
        errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        with connect() as conn:
            conn.execute("SELECT 1 FROM scores LIMIT 1")
        return {"status": "ok"}

    @app.post("/api/scores", status_code=201, dependencies=[Depends(require_token)])
    def post_score(body: ScoreIn, response: Response) -> dict[str, str]:
        with connect() as conn:
            inserted = conn.execute(
                """
                INSERT INTO scores (id, username, song, score, hit_rate, stars, max_combo, played_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (id) DO NOTHING
                """,
                (
                    str(body.id),
                    body.username,
                    body.song,
                    body.score,
                    body.hit_rate,
                    body.stars,
                    body.max_combo,
                    body.played_at.astimezone(timezone.utc).isoformat(timespec="seconds"),
                ),
            ).rowcount
        if not inserted:
            response.status_code = 200
            return {"status": "duplicate"}
        return {"status": "created"}

    @app.get("/api/songs")
    def get_songs() -> dict[str, list[str]]:
        with connect() as conn:
            rows = conn.execute("SELECT DISTINCT song FROM scores ORDER BY song").fetchall()
        return {"songs": [row["song"] for row in rows]}

    @app.get("/api/leaderboard")
    def get_leaderboard(
        song: Annotated[SongTitle, Query()],
        limit: Annotated[int, Query(ge=1, le=50)] = 10,
    ) -> dict[str, object]:
        with connect() as conn:
            rows = conn.execute(
                """
                SELECT username, score, hit_rate, stars, max_combo, played_at
                FROM scores
                WHERE song = ?
                ORDER BY score DESC, hit_rate DESC, max_combo DESC, played_at, id
                LIMIT ?
                """,
                (song, limit),
            ).fetchall()
        return {"song": song, "entries": [dict(row) for row in rows]}

    return app


def create_app_from_env() -> FastAPI:
    """uvicorn --factory 的進入點。"""
    return create_app(
        db_path=Path(os.environ.get("TEMPOBEAT_DB_PATH", DEFAULT_DB_PATH)),
        token=os.environ.get("TEMPOBEAT_API_TOKEN", ""),
    )
