# TempoBeat 監控設定（Prometheus + Grafana）

本目錄對齊 `docs/DESIGN.md §3.6` 規劃，採用 **Provisioning（設定檔自動載入）** 方式建置 Grafana，不需每次啟動都手動新增資料來源或重拉儀表板。

## 目錄結構

- `prometheus.yml`：Prometheus 每 5 秒抓取一次 `pi_node_exporter`（`:9100`）與選做的遊戲筆電 `laptop_game_exporter`（`:9101`）。
- `grafana/provisioning/datasources/prometheus.yml`：自動註冊預設資料來源 `Prometheus`（`http://prometheus:9090`）。
- `grafana/provisioning/dashboards/dashboards.yml`：自動掛載 `/var/lib/grafana/dashboards` 下的儀表板。
- `grafana/dashboards/tempobeat.json`：預建儀表板，包含 5 張圖表：
  1. Pi CPU 使用率（%）
  2. Pi 記憶體使用率（%）
  3. Pi CPU 溫度（°C）
  4. 遊戲主迴圈 FPS（選做，來自筆電 `:9101`）
  5. 音訊 Onset 到判定事件延遲（ms，選做，來自筆電 `:9101`）
- `docker-compose.yml`：正式部署用（Prometheus 保留 2 天資料避免塞滿 SD 卡，且**不對外暴露 port**，只給 Nginx 內部代理）。
- `docker-compose.local.yml`：本機／VM 單獨測試用 override（開 `3000` 與 `9090`）。

## 本機 / VM 快速測試

先從範本建立 `.env` 並設定 `GF_ADMIN_PASSWORD`（`.env` 已在 `.gitignore` 中，不會進入 git）：

```bash
cd monitoring
cp .env.example .env
chmod 600 .env
# 編輯 .env，填入 GF_ADMIN_PASSWORD=<你的密碼>
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d
```

- Grafana：`http://localhost:3000/grafana/`（帳密以 `monitoring/.env` 設定為準）
- Prometheus：`http://localhost:9090/`

## 搭配 Nginx 反向代理（`/grafana/`）

在 Nginx 的 `server` 區塊加入：

```nginx
location /grafana/ {
    proxy_pass http://grafana:3000;
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
}
```

> 備註：Pi 3B 開機後請先確認 `timedatectl` 系統時間正確；若時間未校時，Grafana 查詢時間區間可能會顯示無資料。
