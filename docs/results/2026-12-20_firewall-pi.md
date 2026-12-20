# Pi 防火牆驗收（nftables）

- 日期：2026-12-20
- 負責：A
- 結論先講：**從熱點只連得到 SSH，沒開放的 port 111 被擋下；Tailscale 也受同一份規則限制**。重開機後規則是否自動載入還沒實測。

## 條件

| 項目 | 內容 |
|---|---|
| 被測主機 | Raspberry Pi 3B，nftables 1.1.3，規則檔 `deploy/firewall/pi.nft`（安裝在 `/etc/nftables.conf`，SHA-256 開頭 `4ebc969c`，和 repo 相同） |
| 測試來源 | Windows 筆電，PowerShell 的 `Test-NetConnection` |
| 網路 | 手機熱點：Pi `10.225.249.71`，筆電 `10.225.249.104`；Tailscale：Pi `100.114.9.38` |
| 其他防火牆 | ufw 已移除 |

選 port 111 當對照，是因為 Pi 上的 rpcbind 正在監聽 `0.0.0.0:111`（用 `ss -tln` 確認）。連不上代表被防火牆擋下，不是因為沒有程式在聽。

## 結果

| 連線路徑 | port | 預期 | 結果 |
|---|---|---|---|
| 熱點 | 22（SSH） | 可連 | 可連 |
| 熱點 | 111（rpcbind） | 擋下 | 擋下 |
| Tailscale | 22（SSH） | 可連 | 可連 |
| Tailscale | 111（rpcbind） | 擋下 | 擋下 |

- 從熱點 ping 得到 Pi，符合規則。
- `nft list table inet tempobeat` 的 `dropped` 計數為 11 個封包、728 bytes。
- `nftables.service` 是 enabled、active。
- SSH 已關閉密碼登入和 root 登入（用 `sshd -T` 確認）。

改用 nftables 之前也試過 ufw。Tailscale 會把自己的放行規則排在 ufw 前面，所以從 Tailscale 進來的連線不受 ufw 限制。nftables 的規則在獨立的 table，Tailscale 放行之後仍然要再通過一次，所以擋得住。

## 還沒測的

- 重開機後規則是否自動載入。
- 9100、9101：規則已開放，但 Pi 上還沒有 exporter 在監聽。
- ~~demo 前要移除 `tailscale0` 那條規則，再重測一次。~~ 2026-12-21 決定保留這條規則，不用重測。
