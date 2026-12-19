#!/usr/bin/env bash
# Pi 的防火牆：預設拒絕進入，只對目前的熱點網段開放 SSH 和監控（DESIGN §3.6）。
# 換熱點之後要重跑。會清掉 Pi 上原有的 ufw 規則。
#
#   sudo bash pi-ufw.sh            自動偵測 wlan0 的網段並套用，5 分鐘後自動關閉防火牆
#   sudo bash pi-ufw.sh confirm    確認還連得進來，取消自動關閉
#
# Tailscale 自己的規則排在 ufw 前面，所以從 100.x 連線不受這裡限制，也不能用來驗收。
set -euo pipefail
IFACE="${IFACE:-wlan0}"
PORTS=(22 9100 9101) # SSH、node_exporter、自訂 exporter
ROLLBACK=ufw-rollback

die() { echo "錯誤：$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "要用 sudo 執行"
command -v ufw >/dev/null || die "還沒安裝 ufw：sudo apt install ufw"

case "${1:-}" in
confirm)
  systemctl is-active --quiet "$ROLLBACK.timer" || die "沒有等待確認的規則，可能已經自動關閉。用 sudo ufw status 查看"
  systemctl stop "$ROLLBACK.timer"
  echo "已確認，防火牆會一直開著（重開機後也是）"
  exit 0
  ;;
"") ;;
*) die "不認得的參數：$1" ;;
esac

NET=$(ip -4 route show dev "$IFACE" scope link 2>/dev/null |
  awk '$1 ~ /\// && $1 !~ /^169\.254\./ {print $1; exit}') || true
[ -n "$NET" ] || die "$IFACE 沒有 IPv4 網段，先連上熱點"
echo "只對 $IFACE 的 $NET 開放 TCP ${PORTS[*]}"

# 先排好自動關閉，再動規則，萬一鎖在外面也會自己恢復
systemctl stop "$ROLLBACK.timer" 2>/dev/null || true
systemd-run --quiet --collect --unit="$ROLLBACK" --on-active=5min "$(command -v ufw)" disable

ufw --force reset >/dev/null
ufw default deny incoming
ufw default allow outgoing
for port in "${PORTS[@]}"; do
  ufw allow in on "$IFACE" from "$NET" to any port "$port" proto tcp
done
# pi.local 也會解析成 IPv6 link-local 位址，不開的話 SSH 要先等 IPv6 逾時
ufw allow in on "$IFACE" from fe80::/10 to any port 22 proto tcp
ufw --force enable
ufw status verbose

echo
echo "5 分鐘內從筆電開新的 SSH 連線（用熱點 IP，不要用 100.x），成功後執行："
echo "  sudo bash $0 confirm"
