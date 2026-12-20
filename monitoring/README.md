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
  4. 遊戲主迴圈 FPS（選做，來自筆電 `:9101`，遊戲還沒有輸出這個指標）
  5. 音訊 Onset 到判定事件延遲（ms，選做，同上）
- `docker-compose.yml`：正式部署用（Prometheus 保留 2 天資料避免塞滿 SD 卡，且**不對外暴露 port**，只給 Nginx 內部代理）。
- `docker-compose.local.yml`：本機／VM 單獨測試用 override（開 `3000` 與 `9090`）。

## 測試

平常和 Nginx 一起測：照 [server/README.md](../server/README.md) 啟動，打開 <http://localhost:8080/grafana/>，帳號 `admin`，密碼 `dev-password`。

要直接看 Prometheus 時，在 `monitoring/` 裡單獨啟動：

```bash
docker compose --env-file ../server/local.env.example -f docker-compose.yml -f docker-compose.local.yml up
```

- Grafana：<http://localhost:3000/grafana/>
- Prometheus：<http://localhost:9090/>，`Status > Target health` 可以看每個抓取目標是否正常

自己的電腦上沒有 node_exporter，所以 Pi 的圖表會沒有資料。

## 部署到 Pi

`server/docker-compose.yml` 用 `include` 載入這裡的 `docker-compose.yml`，跟著 `deploy/deploy.sh` 一起部署。

- 密碼是 `deploy/pi.env` 的 `GRAFANA_ADMIN_PASSWORD`。它**只在第一次啟動時生效**，之後要在 Pi 上修改：

  ```bash
  cd /opt/tempobeat/server
  sudo docker compose --env-file /etc/tempobeat/.env exec grafana grafana cli admin reset-admin-password <新密碼>
  ```

- node_exporter 直接裝在 Pi 上，步驟見 [deploy/README.md](../deploy/README.md)。
- Pi 的時間要正確（`timedatectl`），否則 Grafana 會看不到資料。
- Grafana 固定在 12.x，不要改回 `latest`：13.x 用的記憶體大約是兩倍。
