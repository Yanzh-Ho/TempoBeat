# 錄音 SOP（分類器訓練資料）

目的：全員在 Pi 上以 demo 同款硬體與擺位錄製分類器訓練資料（由 B 協調，見 [DESIGN.md](DESIGN.md) §4.2、§6）。

## 1. 檔名規則

工具會自動存成 `data/raw/{person}_{label}_{session}.wav`，並同步寫出同名 `.json`（記錄裝置、取樣率、峰值、削峰與溢位等資訊）：

- **`person`**：錄音者代號，小寫英文字母開頭、僅含小寫英數字（例如 `p1`–`p5`，開錄前由 B 分配固定代號，供留一人驗證使用）。沒有特定打擊者的錄音（喇叭純音樂）一律用 `team`，留一人驗證時這類資料永遠放在訓練集。
- **`label`**：`clap`、`knock` 或 `reject`。
- **`kind`**：細分類（小寫英數字、字母開頭），`reject` **必填**；建議值：`speech`、`laugh`、`cough`、`keyboard`、`mouse`、`bump`、`music`、`mixed`（以上幾種混在同一段）。
- **`session`**：兩位數以上自動遞增編號（`01`、`02`…）；有 `kind` 時格式為 `{kind}-{NN}`。

範例：`data/raw/p1_clap_01.wav`、`data/raw/p1_reject_speech-01.wav`

## 2. 錄音前準備

- [ ] Pi 3B 接妥 5V/2.5A 以上電源、USB 接上 Razer Seiren V3 Mini、桌上備好敲擊板。
- [ ] **依膠帶標記擺位**：麥克風與敲擊板對齊桌上膠帶（與 demo 相同）；Seiren 為超心型指向，拍手與敲擊位置須在麥克風**正前方**。
- [ ] **檢查 tap-to-mute LED**：確認麥克風頂部 LED 不是靜音狀態。
- [ ] **確認音訊裝置**：列出裝置（`>` 為預設輸入；若預設不是 Seiren，後面指令請加 `--device Seiren` 或編號）：
  ```bash
  python tools/record.py devices
  ```
- [ ] **麥克風音量固定 20%**：現有訓練資料大多用這個音量錄，錄音、`live.py` 和 demo 都要一樣。執行 `alsamixer`，按 `F6` 選 Seiren、按 `F4` 切到 Capture，把 `Mic` 調到 **20** 後離開，再存檔，重開機後才會保留（存檔和開機時麥克風都要插著）：
  ```bash
  sudo alsactl store
  ```
  > 錄音檔不會自動記錄音量，`record` 指令請加 `--note "alsa-mic-20%"`；需要寫歌名時寫在一起，例如 `--note "INMU KING, alsa-mic-20%"`。
- [ ] **檢查音量**：在標記位置用力拍幾下與敲幾下，目標最大聲峰值在 **-6 到 -1 dBFS**、**不能出現 `CLIP!`**，按 `Ctrl+C` 結束：
  ```bash
  python tools/record.py check
  ```
  > 若裝置不支援預設 `48000 Hz` 或單聲道，依 A 確認的硬體參數在 `check` 與 `record` 加上 `--samplerate` 或 `--channels 2`。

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

以下指令以 `p1` 為例，請換成自己的代號（若需指定裝置再加 `--device Seiren`）：

```bash
# 拍手與敲擊（各 2 段）
python tools/record.py record --person p1 --label clap --takes 2
python tools/record.py record --person p1 --label knock --takes 2

# 個人拒絕類（各 1 段）
python tools/record.py record --person p1 --label reject --kind speech
python tools/record.py record --person p1 --label reject --kind laugh
python tools/record.py record --person p1 --label reject --kind cough
python tools/record.py record --person p1 --label reject --kind keyboard
python tools/record.py record --person p1 --label reject --kind mouse
python tools/record.py record --person p1 --label reject --kind bump

# 喇叭純音樂（全組一次，由 B 執行；兩首歌各一段，用 --note 註記歌名）
python tools/record.py record --person team --label reject --kind music --duration 90 --note "Happy Birthday"
python tools/record.py record --person team --label reject --kind music --duration 90 --note "INMU KING"
```

## 4. 錄音中規則

- [ ] **每段只能有一種聲音**：拍手或敲擊段不要聊天、笑或碰桌；`bump` 段不要拍手或敲擊板。
- [ ] **錄錯就按 `Ctrl+C` 放棄重錄**：預設中斷不會存檔，整理好再錄一段即可。
- [ ] **不要碰麥克風頂部**：避免誤觸 tap-to-mute 靜音。
- [ ] **看到 `!!!` 警告就重錄**：若終端機出現削峰、輸入溢位（掉樣本）或幾乎沒聲音的 `!!!` 警告，請刪掉該段的 `.wav` 與 `.json`，排除問題後重錄。

## 5. 錄完核對與上傳

- [ ] **核對數量**：執行下方指令，確認自己的各類段數與總分鐘數齊全，且無「命名不符規則」或「未完成的錄音」：
  ```bash
  python tools/record.py status
  ```
- [ ] **刪除暫存檔**：若有殘留的 `.wav.part`（異常中斷留下），直接刪掉。
- [ ] **不要進 git**：`data/` 已列入 `.gitignore`，絕不 commit 錄音檔。
- [ ] **上傳雲端硬碟**：上傳至團隊雲端硬碟並維持 `data/raw/` 資料夾結構，每段的 **`.wav` 和 `.json` 必須一起上傳**。

## 6. 接下來的流程

之後 `tools/segment.py` 會用遊戲裡同一個 onset 偵測器切出每一下，片段標籤直接沿用整段檔名，所以「一段只能有一種聲音」非常重要。

## 附錄：在筆電上錄音（Pi 尚未就緒時的暫行做法）

> **狀態：待組內同意。** DESIGN §4.2 規定用 Pi 加 Seiren 錄音。這個附錄是 Pi 環境拖延時的替代方案，同意前請不要用筆電錄正式資料。

同一支 Seiren、同樣是 48000 Hz 的話，換成哪台電腦本身影響不大。會影響分類器的是**聲音被怎麼處理過**，以及**擺位和房間**。筆電資料必須全部符合下列條件：

- [ ] **關掉音效處理**：Windows「設定 → 系統 → 音效 → Microphone (Razer Seiren V3 Mini)」，把「音訊增強」關閉，「格式」設成 48000 Hz。有裝 Razer Synapse 的話，關閉麥克風的降噪、自動增益等增強功能。自動增益會改變每一下的音量和音色，是最大的風險。
- [ ] **固定增益**：同一頁的「輸入音量」設好後就不要再動，用 `check` 確認最大聲的拍手峰值在 -6 到 -1 dBFS、沒有 `CLIP!`。把音量值寫進 `--note`，例如 `--note "win-vol=80"`。
- [ ] **擺位和 demo 一樣**：同一張桌子、照膠帶標記、同一塊敲擊板。房間反射音佔了特徵的一大部分，換房間或換桌子的影響比換電腦大。
- [ ] **選 WASAPI 裝置**：`python tools/record.py devices` 裡的 Seiren 有三個，選 `Windows WASAPI` 那個（MME 和 DirectSound 會多一層混音器轉換）。
- [ ] **存到 `data/raw_laptop/`**：筆電和 Pi 各自從 `01` 開始編號，存在同一個資料夾一定會撞名。每個指令都要加 `--raw-dir data/raw_laptop`，上傳雲端硬碟時也放在 `data/raw_laptop/`，**不要和 `data/raw/` 混在一起**。

指令範例（Windows PowerShell，先啟動 venv）：

```powershell
python tools/record.py check --device "Seiren WASAPI"
python tools/record.py record --person p1 --label clap --takes 2 --device "Seiren WASAPI" --raw-dir data/raw_laptop --note "win-vol=80"
python tools/record.py status --raw-dir data/raw_laptop
```

**筆電資料能不能拿來訓練，最後用數據決定**：Pi 就緒後錄一小份 Pi 資料當測試集，比較「只用筆電資料訓練」和「只用 Pi 資料訓練」在這份測試集上的準確率。差不多就保留筆電資料；明顯變差就只用 Pi 資料，筆電資料只拿來調整特徵和模型參數。結果存進 `docs/results/`。
