# 中央排行榜伺服器

在 Pi 上用 Docker Compose 執行，設計見 [DESIGN.md](../docs/DESIGN.md) §3.6，部署步驟見 [deploy/README.md](../deploy/README.md)。

| 檔案 | 用途 |
|---|---|
| `nginx/tempobeat.conf` | 提供排行榜網頁；`/api/` 轉到成績 API，`/grafana/` 轉到 Grafana；POST 有 rate limit |
| `web/` | 排行榜網頁，每 5 秒更新一次 |
| `api.py`、`Dockerfile`、`requirements.txt` | 成績 API（FastAPI、SQLite） |
| `docker-compose.yml` | 正式設定，會一併載入 [monitoring/](../monitoring/) 的 Prometheus 和 Grafana |
| `docker-compose.local.yml`、`local.env.example` | 在自己的電腦上測試用 |

## 在自己的電腦上測試

需要 Docker。在 `server/` 裡執行，然後打開 <http://localhost:8080/>：

```bash
docker compose --env-file local.env.example -f docker-compose.yml -f docker-compose.local.yml up --build
```

token 是 `dev-token`。Grafana 在 <http://localhost:8080/grafana/>，帳號 `admin`，密碼 `dev-password`。停止並刪除測試資料：同一行指令，把 `up --build` 換成 `down -v`。

API 的單元測試在 repo 根目錄執行。沒有安裝伺服器的套件時，這些測試會被略過：

```bash
python -m pip install -r server/requirements.txt httpx2
python -m pytest tests/test_server_api.py
```

## API

### `POST /api/scores`

要帶 `Authorization: Bearer <TEMPOBEAT_API_TOKEN>`。欄位就是契約 `ScoreReport`（[tempobeat/shared/score.py](../tempobeat/shared/score.py)），兩邊的限制要一致：

| 欄位 | 型別 | 限制 |
|---|---|---|
| `id` | 字串 | UUID，由遊戲產生。重送時要用同一個 |
| `username` | 字串 | `^[A-Za-z0-9_]{1,16}$` |
| `song` | 字串 | 譜面的 `title`，1–64 字 |
| `score` | 整數 | 0–10,000,000 |
| `hit_rate` | 數字 | 0–1 |
| `stars` | 整數 | 0–3 |
| `max_combo` | 整數 | 0–100,000 |
| `played_at` | 字串 | ISO 8601，**要有時區**，例如 `2026-12-20T20:00:00+08:00` |

每個欄位都是必填，多出來的欄位會被拒絕。

| 回應 | 意思 | 遊戲端該怎麼做 |
|---|---|---|
| `201`、`200` | 已存入；`200` 是之前就收過同一個 `id` | 標記 `synced = 1` |
| `401` | token 錯誤 | 保留，檢查 `.env` |
| `413`、`422` | 資料不符合格式 | 重送也不會成功，標記 `synced = -1`，不再送 |
| `429`、`5xx`、連不上 | 送太快，或伺服器沒開 | 保留，稍後重試 |

rate limit 是每個 IP 每秒 5 筆，可以一次連送約 20 筆。

### `GET /api/songs`

有成績的歌曲：`{"songs": ["APT.", "Attention"]}`

### `GET /api/leaderboard?song=APT.&limit=10`

一首歌的前幾名，`limit` 是 1–50，預設 10。同分時依序比命中率、最大 combo、先後，和本機排行榜相同。

```json
{"song": "APT.", "entries": [{"username": "dio", "score": 128400, "hit_rate": 0.953, "stars": 3, "max_combo": 88, "played_at": "2026-12-20T12:00:00+00:00"}]}
```
