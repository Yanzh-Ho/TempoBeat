"""中央排行榜的成績 API（server/api.py）。

伺服器的套件不在 requirements.txt 裡，沒有安裝時會略過這些測試：
    python -m pip install -r server/requirements.txt httpx2
"""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx2")

from fastapi.testclient import TestClient  # noqa: E402

from tempobeat.shared import ScoreReport  # noqa: E402

API_PATH = Path(__file__).resolve().parents[1] / "server" / "api.py"
AUTH = {"Authorization": "Bearer secret"}


def _load_api():
    spec = importlib.util.spec_from_file_location("tempobeat_server_api", API_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic 要從這裡找到型別
    spec.loader.exec_module(module)
    return module


api = _load_api()


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(api.create_app(tmp_path / "scores.db", "secret"))


def _score(**changes) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "username": "dio",
        "song": "APT.",
        "score": 12000,
        "hit_rate": 0.95,
        "stars": 3,
        "max_combo": 40,
        "played_at": "2026-12-20T20:00:00+08:00",
    } | changes


def _entries(client: TestClient, song: str = "APT.", **params) -> list[dict]:
    res = client.get("/api/leaderboard", params={"song": song} | params)
    assert res.status_code == 200
    return res.json()["entries"]


def test_posted_score_appears_on_leaderboard(client: TestClient) -> None:
    assert client.post("/api/scores", json=_score(), headers=AUTH).status_code == 201
    assert client.get("/api/songs").json() == {"songs": ["APT."]}
    assert _entries(client) == [
        {
            "username": "dio",
            "score": 12000,
            "hit_rate": 0.95,
            "stars": 3,
            "max_combo": 40,
            "played_at": "2026-12-20T12:00:00+00:00",
        }
    ]


def test_resending_same_id_is_accepted_but_stored_once(client: TestClient) -> None:
    score = _score()
    assert client.post("/api/scores", json=score, headers=AUTH).status_code == 201
    again = client.post("/api/scores", json=score, headers=AUTH)
    assert (again.status_code, again.json()) == (200, {"status": "duplicate"})
    assert len(_entries(client)) == 1


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "secret"}])
def test_post_needs_token(client: TestClient, headers: dict) -> None:
    assert client.post("/api/scores", json=_score(), headers=headers).status_code == 401
    assert _entries(client) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "not-a-uuid"},
        {"username": ""},
        {"username": "a" * 17},
        {"username": "<script>"},
        {"username": "dio\n"},
        {"song": ""},
        {"song": "x" * 65},
        {"song": "a\nb"},
        {"score": -1},
        {"score": 10**9},
        {"score": 1.5},
        {"hit_rate": 1.01},
        {"stars": 4},
        {"max_combo": -1},
        {"played_at": "2026-12-20T20:00:00"},  # 沒有時區
        {"password": "hunter2"},
    ],
)
def test_invalid_score_is_rejected(client: TestClient, changes: dict) -> None:
    res = client.post("/api/scores", json=_score(**changes), headers=AUTH)
    assert res.status_code == 422
    assert "hunter2" not in res.text
    assert client.get("/api/songs").json() == {"songs": []}


@pytest.mark.parametrize(
    "extremes",
    [
        {"username": "a", "song": "歌", "score": 0, "hit_rate": 0.0, "stars": 0, "max_combo": 0},
        {"username": "Aa0_" * 4, "song": "歌" * 64, "score": 10**7, "hit_rate": 1.0, "stars": 3, "max_combo": 10**5},
    ],
)
def test_server_accepts_everything_the_game_contract_allows(client: TestClient, extremes: dict) -> None:
    """遊戲和伺服器各寫了一份限制。契約允許的極端值被拒絕時，代表兩邊不一致。"""
    report = ScoreReport(id=uuid.uuid4(), played_at=datetime.now(timezone.utc), **extremes)
    assert client.post("/api/scores", json=report.to_payload(), headers=AUTH).status_code == 201
    assert set(report.to_payload()) == set(api.ScoreIn.model_fields)


def test_nan_hit_rate_is_rejected(client: TestClient) -> None:
    body = json.dumps(_score(hit_rate=float("nan")))
    res = client.post("/api/scores", content=body, headers=AUTH | {"Content-Type": "application/json"})
    assert res.status_code == 422


def test_ranking_breaks_ties_like_the_local_leaderboard(client: TestClient) -> None:
    ranked = [
        _score(username="first", score=200, hit_rate=0.5),
        _score(username="second", score=100, hit_rate=0.9, max_combo=5),
        _score(username="third", score=100, hit_rate=0.8, max_combo=9),
        _score(username="fourth", score=100, hit_rate=0.8, max_combo=8, played_at="2026-12-20T12:00:00Z"),
        _score(username="fifth", score=100, hit_rate=0.8, max_combo=8, played_at="2026-12-20T13:00:00Z"),
    ]
    for score in [_score(song="Attention", score=999), *reversed(ranked)]:
        client.post("/api/scores", json=score, headers=AUTH)
    assert [e["username"] for e in _entries(client)] == [s["username"] for s in ranked]
    assert [e["username"] for e in _entries(client, limit=2)] == ["first", "second"]


def test_scores_survive_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "scores.db"
    TestClient(api.create_app(db_path, "secret")).post("/api/scores", json=_score(), headers=AUTH)
    assert len(_entries(TestClient(api.create_app(db_path, "secret")))) == 1


def test_empty_token_refuses_to_start(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError):
        api.create_app(tmp_path / "scores.db", "")
