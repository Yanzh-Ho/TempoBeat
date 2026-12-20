# 錄音 SOP（分類器訓練資料）

目的：在 demo 用的遊戲筆電上，以 demo 同款硬體與擺位錄製分類器資料（由 B 協調，見 [DESIGN.md](DESIGN.md) §4.2、§6）。

> **2026-12-20：遊戲改在筆電上執行，錄音也跟著改用筆電。** 現有的 `data/raw/` 是用 Pi 加同一支 Seiren 錄的（設定見附錄），先不要刪。
>
> **2026-12-21：第 0 節的驗證已完成，也不再補錄說話聲和笑聲，目前沒有要錄的東西。** 以下流程保留當紀錄；之後如果要重錄，從第 1 節開始。

## 0. 先驗證現有的模型

同一支 Seiren、同樣是 48000 Hz 的話，換成哪台電腦本身影響應該不大，真正會影響分類器的是聲音被怎麼處理過，以及擺位和房間。這點要用數據確認：

1. 依第 2 節設定好筆電，用現有模型即時試打，記下拍手、敲擊和雜音各自的判斷結果：
   ```powershell
   python tools/live.py --device "Seiren WASAPI" --log data/live.csv
   ```
2. 每人錄 `clap`、`knock` 各 1 段，再錄幾段 `reject`，當作測試集。指令和第 3 節相同，但資料夾改成 `data/raw_laptop_test`，**不要拿來訓練**。
3. B 用現有模型測這份測試集，結果存進 `docs/results/`。clap、knock 的準確率 ≥ 95%，就沿用現有模型；不到的話，才依第 3 節用筆電完整重錄並重新訓練。

## 1. 檔名規則

工具會自動存成 `{person}_{label}_{session}.wav`，並同步寫出同名 `.json`（記錄裝置、取樣率、峰值、削峰與溢位等資訊）。

**筆電錄的一律存到 `data/raw_laptop/`**：兩邊都從 `01` 開始編號，和 Pi 錄的 `data/raw/` 放在一起會撞名。`p1` 在 2026-12-14 已經用筆電錄過一批，錄音前先從雲端硬碟下載現有的 `data/raw_laptop/`，編號才會接續下去。

- **`person`**：錄音者代號，小寫英文字母開頭、僅含小寫英數字（例如 `p1`–`p5`，開錄前由 B 分配固定代號，供留一人驗證使用）。沒有特定打擊者的錄音（喇叭純音樂）一律用 `team`，留一人驗證時這類資料永遠放在訓練集。
- **`label`**：`clap`、`knock` 或 `reject`。
- **`kind`**：細分類（小寫英數字、字母開頭），`reject` **必填**；建議值：`speech`、`laugh`、`cough`、`keyboard`、`mouse`、`bump`、`music`、`mixed`（以上幾種混在同一段）。
- **`session`**：兩位數以上自動遞增編號（`01`、`02`…）；有 `kind` 時格式為 `{kind}-{NN}`。

範例：`data/raw_laptop/p1_clap_01.wav`、`data/raw_laptop/p1_reject_speech-01.wav`

## 2. 錄音前準備

- [ ] 用 demo 的那台筆電，接上電源、USB 接上 Razer Seiren V3 Mini、桌上備好敲擊板。
- [ ] **依膠帶標記擺位**：麥克風、敲擊板與筆電對齊桌上膠帶（與 demo 相同，同一張桌子）；Seiren 為超心型指向，拍手與敲擊位置須在麥克風**正前方**。
- [ ] **檢查 tap-to-mute LED**：確認麥克風頂部 LED 不是靜音狀態。
- [ ] **關掉音效處理**：Windows「設定 → 系統 → 音效 → Microphone (Razer Seiren V3 Mini)」，把「音訊增強」關閉，「格式」設成 48000 Hz。有裝 Razer Synapse 的話，關閉麥克風的降噪、自動增益等增強功能。自動增益會改變每一下的音量和音色，是最大的風險。
- [ ] **選 WASAPI 裝置**：先啟動 venv，再列出裝置。Seiren 會出現好幾個，選 `Windows WASAPI` 那個（MME 和 DirectSound 會多一層混音器轉換），也就是 `--device "Seiren WASAPI"`：
  ```powershell
  python tools/record.py devices
  ```
- [ ] **檢查並固定麥克風音量**：在標記位置用力拍幾下與敲幾下，調整同一頁的「輸入音量」，讓最大聲峰值在 **-6 到 -1 dBFS**、**不能出現 `CLIP!`**，按 `Ctrl+C` 結束：
  ```powershell
  python tools/record.py check --device "Seiren WASAPI"
  ```
  > 調好後就不要再動，**錄音、`live.py` 和 demo 都用同一個值**。Windows 的百分比和 Pi 上 `alsamixer` 的 20% 不是同一個刻度，不要直接照抄。錄音檔不會自動記錄音量，要寫進 `--note`，例如 `--note "win-vol=80"`。

## 3. 錄音清單與指令

每段預設 60 秒（`--duration 60`）、開始前倒數 3 秒（`--countdown 3`）。因每下間隔須 **≥ 0.5 秒**，單段 60 秒不足 150 下，故 `clap` 與 `knock` 每類至少錄 **2 段**（`--takes 2`，段間按 `Enter` 繼續、輸入 `q` 結束）。

| 對象 | 項目 | 目標量 | 錄音要點 |
|---|---|---|---|
| 每人 | `clap` | 約 150 下（至少 2 段） | 正前方膠帶標記處拍手，力道輕重交替，每下間隔 ≥ 0.5 秒 |
| 每人 | `knock` | 約 150 下（至少 2 段） | 指節敲膠帶標記處敲擊板，力道輕重交替，每下間隔 ≥ 0.5 秒 |
| 每人 | `reject`：`speech` | 1 段 | 玩家位置正常說話、聊天，音量有大有小 |
| 每人 | `reject`：`laugh` | 1 段 | 玩家位置笑聲（可多人一起） |
| 每人 | `reject`：`cough` | 1 段 | 咳嗽、清喉嚨，每下間隔 ≥ 0.5 秒 |
| 每人 | `reject`：`keyboard` | 1 段 | 麥克風附近打字、敲鍵盤 |
| 每人 | `reject`：`mouse` | 1 段 | 麥克風附近點滑鼠、滾滾輪 |
| 每人 | `reject`：`bump` | 1 段 | 碰桌子、放杯子/手機、移椅子（不要拍手或敲擊板） |
| **全組一次（B 安排）** | `reject`：`music` | 2 段（兩首歌各 1 段） | 喇叭放麥克風側後方約 120–130°、以 demo 音量播兩首歌，整段不打擊 |

以下指令以 `p1` 為例，請換成自己的代號。每個指令都要帶裝置、資料夾和音量，所以先在 PowerShell 存成 `$opts`（`win-vol` 換成實際的值；重開視窗後要再設一次）：

```powershell
$opts = "--device", "Seiren WASAPI", "--raw-dir", "data/raw_laptop", "--note", "win-vol=80"

# 拍手與敲擊（各 2 段）
python tools/record.py record --person p1 --label clap --takes 2 @opts
python tools/record.py record --person p1 --label knock --takes 2 @opts

# 個人拒絕類（各 1 段）
python tools/record.py record --person p1 --label reject --kind speech @opts
python tools/record.py record --person p1 --label reject --kind laugh @opts
python tools/record.py record --person p1 --label reject --kind cough @opts
python tools/record.py record --person p1 --label reject --kind keyboard @opts
python tools/record.py record --person p1 --label reject --kind mouse @opts
python tools/record.py record --person p1 --label reject --kind bump @opts

# 喇叭純音樂（全組一次，由 B 執行；兩首歌各一段，用 --note 註記歌名，音量寫在一起）
python tools/record.py record --person team --label reject --kind music --duration 90 @opts --note "Happy Birthday, win-vol=80"
python tools/record.py record --person team --label reject --kind music --duration 90 @opts --note "INMU KING, win-vol=80"
```

## 4. 錄音中規則

- [ ] **每段只能有一種聲音**：拍手或敲擊段不要聊天、笑或碰桌；`bump` 段不要拍手或敲擊板。
- [ ] **錄錯就按 `Ctrl+C` 放棄重錄**：預設中斷不會存檔，整理好再錄一段即可。
- [ ] **不要碰麥克風頂部**：避免誤觸 tap-to-mute 靜音。
- [ ] **看到 `!!!` 警告就重錄**：若終端機出現削峰、輸入溢位（掉樣本）或幾乎沒聲音的 `!!!` 警告，請刪掉該段的 `.wav` 與 `.json`，排除問題後重錄。

## 5. 錄完核對與上傳

- [ ] **核對數量**：執行下方指令，確認自己的各類段數與總分鐘數齊全，且無「命名不符規則」或「未完成的錄音」：
  ```powershell
  python tools/record.py status --raw-dir data/raw_laptop
  ```
- [ ] **刪除暫存檔**：若有殘留的 `.wav.part`（異常中斷留下），直接刪掉。
- [ ] **不要進 git**：`data/` 已列入 `.gitignore`，絕不 commit 錄音檔。
- [ ] **上傳雲端硬碟**：上傳至團隊雲端硬碟並維持 `data/raw_laptop/` 資料夾結構，每段的 **`.wav` 和 `.json` 必須一起上傳**。

## 6. 接下來的流程

之後 `tools/segment.py` 會用遊戲裡同一個 onset 偵測器切出每一下，片段標籤直接沿用整段檔名，所以「一段只能有一種聲音」非常重要。

筆電和 Pi 的片段分開存，才能分別訓練和比較：

```powershell
python tools/segment.py --raw-dir data/raw_laptop --out-dir data/segments_laptop
python tools/train.py --segments-dir data/segments_laptop --model-out data/models/classifier_laptop.joblib
```

## 附錄：現有的 Pi 錄音（`data/raw/`）

2026-12-20 以前，遊戲預定在 Pi 上執行，訓練資料也是在 Pi 上錄的。以下是當時的設定，供比較資料時參考：

- 硬體：Raspberry Pi 3B 加 Razer Seiren V3 Mini，48000 Hz 單聲道。
- 麥克風音量：大多是 `alsamixer` 的 Capture `Mic` **20%**。沒有在 `--note` 註明音量的錄音都是 20%。
- 更早（2026-12-17）有一批用 GM303 麥克風錄的資料，音色和背景雜訊都不同，**不能和 Seiren 的資料混在一起訓練**（見 [results/2026-12-17_classifier-v0-pi.md](results/2026-12-17_classifier-v0-pi.md)）。
