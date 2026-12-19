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

# 4. 重啟，20 秒後確認還是同一個 process。不能只看 is-active：一直崩潰重啟的服務，
#    檢查的瞬間也可能是 active
echo "重啟服務，20 秒後檢查"
ssh "$PI" '
  pid() { systemctl show -p MainPID --value tempobeat; }
  if sudo -n systemctl restart tempobeat && before=$(pid) && sleep 20 &&
    [ "$before" != 0 ] && [ "$before" = "$(pid)" ]; then
    echo "部署成功：遊戲已連續執行 20 秒"
  else
    echo "部署失敗：遊戲沒有持續執行，最後 30 行 log：" >&2
    sudo -n journalctl -u tempobeat -n 30 --no-pager >&2
    exit 1
  fi'
