# TempoBeat 監控設定（Prometheus + Grafana）

本目錄對齊 `docs/DESIGN.md §3.6` 規劃，採用 **Provisioning（設定檔自動載入）** 方式建置 Grafana，不需每次啟動都手動新增資料來源或重拉儀表板。

## 目錄結構

- `prometheus.yml`：Prometheus 每 5 秒抓取一次 `pi_node_exporter`（`:9100`）與遊戲筆電 `laptop_game_exporter`（`:9101`）。
- `grafana/provisioning/datasources/prometheus.yml`：自動註冊預設資料來源 `Prometheus`（`http://prometheus:9090`）。
- `grafana/provisioning/dashboards/dashboards.yml`：自動掛載 `/var/lib/grafana/dashboards` 下的儀表板。
- `grafana/dashboards/tempobeat.json`：預建儀表板，包含 6 張圖表：
  1. Pi CPU 使用率（%）
  2. Pi 記憶體使用率（%）
  3. Pi CPU 溫度（°C）
  4. 遊戲主迴圈 FPS（來自筆電 `:9101`，以下相同）
  5. 事件延遲：麥克風收到打擊（onset）到進入判定的時間，最近 30 秒的中位數和 p95
  6. 麥克風每分鐘偵測到幾次拍手、敲擊和雜音（`reject`）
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

自己的電腦上沒有 node_exporter，所以 Pi 的圖表會沒有資料。要看到遊戲的圖表，就在同一台電腦的 `.env` 設定 `TEMPOBEAT_METRICS_PORT=9101`，再啟動遊戲。

## 遊戲的 FPS 和事件延遲

遊戲在筆電的 `http://<筆電的 IP>:9101/metrics` 提供指標，Pi 的 Prometheus 主動來抓。遊戲沒開時，抓取目標顯示 down 是正常的；抓不到也不影響遊戲。程式在 [tempobeat/game/metrics.py](../tempobeat/game/metrics.py)。

| 指標 | 意義 |
|---|---|
| `tempobeat_frames_total` | 累計幀數，`irate()` 就是 FPS |
| `tempobeat_event_latency_seconds` | 事件延遲的 histogram，標籤 `sound` 是 `clap`、`knock` 或 `reject`。只算麥克風，不算鍵盤；麥克風關閉時不算 |

分類器要等 onset 後 60–90 ms 的聲音才能判斷，所以延遲一定比這個數字大。判定用的是打擊實際發生的時間，延遲只影響畫面回饋的快慢。

### 設定

兩台都連上熱點後，在 Pi 上用 `ip addr`、在筆電上用 `ipconfig` 查 IP。

1. 筆電：用**系統管理員**的 PowerShell 在 repo 根目錄設定防火牆，只讓 Pi 連進來。要在啟動遊戲之前做：

   ```powershell
   $python = .venv\Scripts\python -c "import sys; print(sys._base_executable)"
   New-NetFirewallRule -DisplayName "TempoBeat metrics" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 9101 -Program $python -RemoteAddress <Pi 的 IP>
   ```

   如果 Windows 曾經跳出 Python 的「允許存取」視窗，不管當時按了什麼，都要刪掉它留下的規則。按取消會留下封鎖規則，Pi 會連不進來；按允許會對整個網段開放：

   ```powershell
   Get-NetFirewallRule -DisplayName "python.exe" | Remove-NetFirewallRule
   ```

2. 筆電：在 repo 根目錄的 `.env` 加上 `TEMPOBEAT_METRICS_PORT=9101`，重新啟動遊戲。終端機會顯示指標的網址，用瀏覽器打開確認有內容。
3. Pi：在 `deploy/pi.env` 填 `LAPTOP_IP=<筆電的 IP>`，再執行 `deploy/deploy.sh`。

換熱點之後 IP 會變，不用重新部署：

- 筆電（系統管理員）：`Set-NetFirewallRule -DisplayName "TempoBeat metrics" -RemoteAddress <Pi 的新 IP>`
- Pi：用 `sudo nano /etc/tempobeat/.env` 修改 `LAPTOP_IP`，再執行 `sudo systemctl restart tempobeat-server`。下次部署會用 `deploy/pi.env` 蓋掉，所以那邊也要改

Grafana 沒有遊戲的資料時，在 Pi 上執行 `curl -m 5 http://<筆電的 IP>:9101/metrics`。有內容就檢查 `LAPTOP_IP`；逾時就檢查筆電的防火牆；連線被拒絕就是遊戲沒開，或沒有設定 port。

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
