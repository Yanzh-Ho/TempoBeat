# 部署伺服器到 Pi

Pi 用 Docker Compose 執行中央排行榜和監控（見 [DESIGN.md](../docs/DESIGN.md) §3.6）。遊戲在筆電上執行，不由這裡部署。

| 檔案 | 用途 |
|---|---|
| `deploy.sh` | 把 `server/`、`monitoring/` 和 `.env` 送到 Pi，準備映像檔，重啟並檢查 |
| `tempobeat-server.service` | 開機時啟動 Docker Compose |
| `firewall/pi.nft` | Pi 的防火牆規則 |
| `ssh/00-tempobeat.conf` | 關閉密碼登入和 root 登入，放在 `/etc/ssh/sshd_config.d/` |
| `pi.env.example` | Pi 的 secret，複製成 `pi.env` 再填值 |
| `laptop.env.example` | 遊戲筆電的設定，複製成 repo 根目錄的 `.env` 再填值 |

## 第一次設定

`tempobeat-pi` 是 `~/.ssh/config` 裡的主機名稱，登入的帳號要能用 `sudo`。以下在 repo 根目錄執行，Windows 要用 WSL。

1. 把設定檔傳到 Pi，然後登入：

   ```bash
   scp deploy/tempobeat-server.service deploy/firewall/pi.nft tempobeat-pi:
   ssh tempobeat-pi
   ```

2. 如果這台 Pi 之前裝過遊戲，先移除。`/var/lib/tempobeat/` 裡有舊的帳號和成績，不要刪：

   ```bash
   sudo systemctl disable --now tempobeat
   sudo rm /etc/systemd/system/tempobeat.service
   cd /opt/tempobeat && ls -A
   sudo rm -r tempobeat charts assets data requirements.txt .venv
   cd
   ```

3. 安裝 Docker 和 node_exporter，建立使用者和資料夾。`tempobeat` 不要加入 `docker` 群組，那等於給它 root 權限：

   ```bash
   sudo apt install docker.io docker-cli docker-compose rsync curl
   sudo apt install --no-install-recommends prometheus-node-exporter
   id tempobeat || sudo useradd --system --create-home --home-dir /var/lib/tempobeat tempobeat
   sudo install -d -o "$USER" /opt/tempobeat
   sudo install -d /etc/tempobeat
   ```

4. 安裝 systemd unit。先不要啟動，第一次部署時會啟動：

   ```bash
   sudo install -m 644 ~/tempobeat-server.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable tempobeat-server
   ```

5. 更新防火牆。先檢查語法，再載入；載入後**不要關掉目前的連線**，另開一個視窗確認 SSH 還連得上：

   ```bash
   sudo nft -c -f ~/pi.nft && sudo install -m 755 ~/pi.nft /etc/nftables.conf
   sudo systemctl enable nftables
   sudo systemctl reload-or-restart nftables
   ```

6. 選做：Pi 不再需要桌面，關掉可以省記憶體，重開機後生效：`sudo systemctl set-default multi-user.target`

## 部署

第一次部署前，先建立 `deploy/pi.env`：`cp deploy/pi.env.example deploy/pi.env`，然後填值。

`deploy.sh` 在 Pi 上需要 `sudo`，但不會問密碼。不要為此設定免密碼 `sudo`：那樣拿到 SSH 私鑰的人就有 root 權限。改成部署期間才授權，需要兩個視窗：

1. 視窗 1 登入 Pi，執行這行並輸入密碼，然後放著不要關。它每分鐘延長一次授權，避免部署太久而失效：

   ```bash
   sudo -v && while sleep 60; do sudo -n -v || break; done
   ```

2. 視窗 2 在 repo 根目錄部署。第一次要下載約 500 MB 的映像檔，用手機熱點會算流量：

   ```bash
   ./deploy/deploy.sh
   ```

3. 部署完成後，回到視窗 1 按 `Ctrl+C`，再執行 `sudo -k` 收回授權。

出現 `sudo: a password is required` 時，通常是視窗 1 沒有開著。這個做法需要所有連線共用 `sudo` 授權，Raspberry Pi OS 預設就是這樣（`/etc/sudoers.d/010_global-tty`）；其他系統要自己設定 `Defaults timestamp_type=global`。

最後出現「部署成功」才算完成。失敗時會列出容器狀態和最後幾行 log。腳本只從 Pi 自己檢查網頁，防火牆要另外從筆電或手機打開 `http://<Pi 的 IP>/` 確認。

修改 `tempobeat-server.service` 或 `pi.nft` 之後，要重做上面的步驟 1、4、5，`deploy.sh` 不會更新它們。

## `server/` 和 `monitoring/` 要符合的條件

- Compose 檔放在 `server/docker-compose.yml`。部署後的位置是 `/opt/tempobeat/server/` 和 `/opt/tempobeat/monitoring/`，所以 Compose 可以用 `../monitoring/` 引用監控設定。
- **只有 Nginx 可以寫 `ports`**，而且是 `80:80`。`http://localhost/` 要回應 200，部署檢查會用到。
- 每個服務都要一直執行，並設定 `restart: unless-stopped`。執行一次就結束的服務會被判定為部署失敗。
- 成績 API 用 `user: "${TEMPOBEAT_UID}:${TEMPOBEAT_GID}"` 執行，資料庫放在 `/var/lib/tempobeat/`。這兩個變數由 `deploy.sh` 加進 `.env`。
- secret 用 `${TEMPOBEAT_API_TOKEN}`、`${GRAFANA_ADMIN_PASSWORD}` 取得，不要在 `server/` 裡放 `.env`，它不會被部署。
- Prometheus 抓 node_exporter 時連 `host.docker.internal:9100`，並在 Compose 設定 `extra_hosts: ["host.docker.internal:host-gateway"]`。要用 Compose 建立的網路，防火牆只放行 `br-*`。
