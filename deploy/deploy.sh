#!/usr/bin/env bash
set -euo pipefail
PI="${1:-tempobeat-pi}"
DEST=/opt/tempobeat
cd "$(dirname "$0")/.."

echo "部署 $(git rev-parse --short HEAD)（$(git branch --show-current)）到 $PI"
[ -z "$(git status --porcelain)" ] || echo "注意：有尚未 commit 的修改，也會一起部署"

# 1. 程式碼：只送遊戲執行需要的東西
rsync -rltpzR --delete --itemize-changes \
  --chmod=D755,F644 --exclude='__pycache__/' \
  tempobeat charts assets requirements.txt data/models/classifier.joblib \
  "$PI:$DEST/"

# 2. 套件：requirements.txt 有變才安裝
ssh "$PI" "cd $DEST && { cmp -s requirements.txt .venv/installed.txt ||
  { .venv/bin/python -m pip install -r requirements.txt && cp requirements.txt .venv/installed.txt; }; }"

# 3. .env：從 stdin 傳，先寫新檔再換掉舊檔
if [ -f deploy/pi.env ]; then
  tr -d '\r' < deploy/pi.env | ssh "$PI" 'sudo -n sh -c "umask 077
    cat > /etc/tempobeat/.env.new &&
    chown tempobeat:tempobeat /etc/tempobeat/.env.new &&
    mv /etc/tempobeat/.env.new /etc/tempobeat/.env"'
fi

# 4. 重啟，10 秒後確認還活著，失敗就印 log
ssh "$PI" 'sudo -n systemctl restart tempobeat && sleep 10 &&
  systemctl is-active tempobeat || { sudo -n journalctl -u tempobeat -n 30 --no-pager; exit 1; }'