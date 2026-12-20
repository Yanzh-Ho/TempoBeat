#!/usr/bin/env bash
# 把伺服器（server/、monitoring/）部署到 Pi。遊戲在筆電上執行，不由這個腳本安裝。
#   ./deploy/deploy.sh [SSH 主機名稱]     預設是 tempobeat-pi
# 第一次部署前的準備見 deploy/README.md。Windows 沒有 rsync，要在 WSL 裡執行。
set -euo pipefail
PI="${1:-tempobeat-pi}"
DEST=/opt/tempobeat
cd "$(dirname "$0")/.."

die() { echo "錯誤：$*" >&2; exit 1; }
[ -f server/docker-compose.yml ] || die "找不到 server/docker-compose.yml"
[ -d monitoring ] || die "找不到 monitoring/"
if [ -f deploy/pi.env ]; then
  grep -q '^TEMPOBEAT_API_TOKEN=[^[:space:]]' deploy/pi.env || die "deploy/pi.env 的 TEMPOBEAT_API_TOKEN 是空的"
fi

echo "部署 $(git rev-parse --short HEAD)（$(git branch --show-current)）到 $PI"
[ -z "$(git status --porcelain)" ] || echo "注意：有尚未 commit 的修改，也會一起部署"

# 1. 程式碼和設定檔。排除的檔案不會送過去，也不會被 --delete 刪掉
rsync -rltpzR --delete --itemize-changes \
  --chmod=D755,F644 --exclude='__pycache__/' --exclude='.env' --exclude='*.env' \
  server monitoring "$PI:$DEST/"

# 2. .env：從 stdin 傳，先寫新檔再換掉舊檔。容器要用 tempobeat 的 UID 執行，
#    每台機器的 UID 不一定相同，所以在 Pi 上查了再寫進去
if [ -f deploy/pi.env ]; then
  { tr -d '\r' < deploy/pi.env; echo; } | ssh "$PI" 'sudo -n sh -c "set -e; umask 077
    uid=\$(id -u tempobeat); gid=\$(id -g tempobeat)
    { cat; echo TEMPOBEAT_UID=\$uid; echo TEMPOBEAT_GID=\$gid; } > /etc/tempobeat/.env.new
    chown root:root /etc/tempobeat/.env.new
    mv /etc/tempobeat/.env.new /etc/tempobeat/.env"'
fi

# 3. 準備映像檔，這時舊的容器還在執行。然後重啟，20 秒後確認容器都還是同一次啟動。
#    不能只看是不是 running：一直崩潰重啟的容器，檢查的瞬間也可能是 running
ssh "$PI" 'bash -s' <<'REMOTE'
set -euo pipefail
cd /opt/tempobeat/server
compose() { sudo -n docker compose --env-file /etc/tempobeat/.env "$@"; }
# 每個容器一行：名稱、狀態、啟動時間、health（沒有設定 healthcheck 就是 -）
state() {
  compose ps -aq | xargs -r sudo -n docker inspect -f \
    '{{.Name}} {{.State.Status}} {{.State.StartedAt}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' | sort
}
fail() {
  echo "部署失敗：$*" >&2
  compose ps -a >&2 || true
  compose logs --tail 30 --no-color >&2 || true
  sudo -n journalctl -u tempobeat-server -n 15 --no-pager >&2 || true
  exit 1
}

sudo -n test -f /etc/tempobeat/.env || { echo "Pi 上沒有 /etc/tempobeat/.env，請先建立 deploy/pi.env" >&2; exit 1; }
echo "準備映像檔"
compose pull --ignore-buildable --quiet </dev/null
compose build </dev/null

echo "重啟服務，20 秒後檢查"
sudo -n systemctl restart tempobeat-server </dev/null || fail "服務沒有啟動"
before=$(state)
sleep 20
after=$(state)
want=$(compose config --services | wc -l)
running=$(awk '$2 == "running" && $4 != "unhealthy"' <<<"$after" | wc -l)
[ "$running" -ge "$want" ] || fail "$want 個服務只有 $running 個正常執行"
[ "$(cut -d" " -f1-3 <<<"$before")" = "$(cut -d" " -f1-3 <<<"$after")" ] || fail "有容器在 20 秒內重新啟動"
curl -fsS -m 5 -o /dev/null http://localhost/ || fail "http://localhost/ 沒有正常回應"
echo "部署成功：$want 個服務已連續執行 20 秒"
REMOTE
