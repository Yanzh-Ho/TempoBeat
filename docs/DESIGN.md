# TempoBeat 設計文件

> 狀態：2026-12-13 全組定案。改動任何「決定」前，先在組內討論，再更新本文件。
> 2026-12-18 修訂：拿掉「所有功能都在 Pi 上」的限制，加入跑在筆電上的周邊服務，並和 LSA 課程內容連結。見 §1、§3.6、§11。
> 2026-12-20 修訂：**筆電和 Pi 的角色對調**。在 Pi 3B 上實測後，硬體不足以支撐遊玩（以側錄影片佐證，不另外量數據），所以遊戲改在筆電上執行，中央排行榜和監控改在 Pi 上執行。要跟著改的檔案和要重做的實驗見 §7。2026-12-20 以前的 `docs/results/` 是在舊架構下量的，保留原樣當紀錄。
> 2026-12-21 修訂：決定使用**喇叭模式**（§3.5）；歌曲增為 4 首（§2.6）；現有模型已在筆電上驗證過，不再補錄說話聲和笑聲（§4.2）；Pi 的防火牆保留 Tailscale 規則（§3.6）；demo 不準備備用筆電和備用 SD 卡（§9）。
> `tempobeat/shared/` 裡的介面契約，必須全組同意才能修改（見 [AGENTS.md](../AGENTS.md)）。

## 1. 專案概要

在筆電上執行的音樂節奏遊戲，搭配一台 Raspberry Pi 當伺服器。玩家用**拍手**和**敲擊板**兩種聲音，在正確的時間打出正確類型的音符。麥克風收音後，先用 onset 偵測找出「打擊發生的時間」，再用一個小型分類器判斷「打擊的類型」。

- 開發時程：**2 週**，5 人，使用 AI agent 輔助開發。
- 硬性限制：**遊戲核心在筆電上獨立執行，不依賴網路**。遊戲核心包括音訊、onset、分類、判定、畫面、帳號和本機排行榜。
- 周邊服務：中央排行榜和監控跑在 **Raspberry Pi 3B 上的 Docker Compose**，和筆電透過手機熱點連線（§3.6）。周邊服務掛掉不影響遊玩。
- 課程連結：本專案是 LSA（Linux 系統管理）課程的期末專題，各章節在專案裡的對應位置見 §11。
- demo 的觀眾：助教和老師。**助教會親自試玩**。

## 2. 玩法

### 2.1 音符

- 音符有類型：**拍手（clap）** 和 **敲擊（knock）**。時間和類型都正確才算命中。
- 分類器多一個 **拒絕類（reject）**，用來丟掉說話聲、音樂漏音、碰撞聲等誤觸。它不是第 3 種音符。

### 2.2 畫面版面

- 兩條**水平**軌道，音符**由右往左**移動。**上軌是拍手**（手在空中），**下軌是敲擊**（手在桌上），對應身體實際的動作位置。
- 每個音符用三種方式提示類型：**位置、顏色、圖示**（拍手畫張開的雙手，敲擊畫握拳的指節）。有色弱的玩家也能分辨。
- **偵測指示器**放在判定線旁邊，即時顯示分類結果，例如 `CLAP 0.93`。拒絕類也要顯示，用灰色。這是 demo 時展示分類器運作的重點。
- 美術風格：做出自己的視覺識別，不要模仿任何現有音遊的外觀。

### 2.3 判定規則

所有時間單位是秒，`song_start`、`audio_offset` 的定義見 §3.3。

1. 打擊在歌曲中的時間：`hit = event.t - song_start - audio_offset`
2. 在還沒判定過的音符中，找 `|hit - note.time| <= 0.120` 且最接近的那一個：
   - 找不到：**忽略**（空打不扣分）。
   - 類型正確且 `|Δ| <= 0.060`：**PERFECT**。
   - 類型正確且 `0.060 < |Δ| <= 0.120`：**GOOD**，同時標示 **EARLY**（Δ < 0）或 **LATE**（Δ > 0）。
   - 類型錯誤：**WRONG**，音符被消耗掉，計為 Miss。畫面用不同的顏色和文字顯示。
3. 標籤為 `reject` 的事件不參與判定，只顯示在偵測指示器上。
4. 歌曲時間超過 `note.time + 0.120` 還沒被打到的音符：**MISS**。
5. combo：PERFECT 和 GOOD 加 1；MISS 和 WRONG 歸零。
6. 分數：PERFECT 1000 分、GOOD 600 分，每 10 combo 加成 10%，最高 50%。星數看命中率：90% 以上 3 顆、70% 以上 2 顆、50% 以上 1 顆。

判定窗口刻意比一般商業音遊寬：音訊擷取和播放都有時間抖動、分類器有誤差，而且試玩的助教是新手。

### 2.4 回饋

- **每一次打擊都不播音效。** 玩家自己的拍手聲就是零延遲的打擊音。系統音效一定比打擊晚（要等偵測、分類和音訊輸出），反而讓玩家覺得沒對到拍；從喇叭播出還會被麥克風收進去，再觸發一次 onset。
- 每次打擊的視覺回饋：
  - 判定文字用 easing 彈出。
  - 判定線上的爆裂特效：預先算好的 sprite，用該類型的顏色。
  - 判 GOOD 時加註 EARLY 或 LATE。
- 持續性的視覺回饋：combo 數字的縮放脈動、背景隨拍子輕微脈動、Miss 時短暫的紅色閃爍。
- 音效只放在結算畫面。**遊玩途中除了音樂，不放任何聲音**，因為喇叭的聲音會被麥克風收進去。
- 結算畫面：分數、各判定數量、最大 combo、**拍手和敲擊各自的命中率**、**平均時間偏差**（例如「平均 LATE 12ms」）。

### 2.5 畫面流程

標題 → 登入或註冊 → 選歌（4 首，可進入排行榜）→ 延遲校正 → 遊玩 → 結算。

- **帳號**存在遊戲筆電本機的 SQLite（`~/.tempobeat/tempobeat.db`）。密碼用 PBKDF2 加鹽雜湊，只在筆電上比對，不會傳到伺服器（Pi）。
- 帳號名稱：1–16 字元，限 `[A-Za-z0-9_]`。理由是 pygame 上的中文輸入法不可靠，伺服器端也比較好驗證。
- 同一位玩家連玩多首歌時保持登入，回到標題才登出。

- 延遲校正**每次開始遊戲前都要做**，不放進設定選單。流程約 15 秒：玩家跟著節拍器拍約 16 下，取 `(打擊時間 - 拍點時間)` 的**中位數**，當作 `audio_offset`，存到本機的設定檔（不 commit）。
- **鍵盤輸入**隨時都能用（登入畫面除外）：F 鍵是拍手，J 鍵是敲擊。這是開發時的模擬輸入，也是 demo 時麥克風故障的備援。按 **S** 開關麥克風；關閉時忽略麥克風偵測到的打擊。
- **暫停**：延遲校正和遊玩時按 Esc 或 P，或點右上角的按鈕。校正暫停時節拍器停住，恢復後拍點順延；可以重新校正、返回選歌，或回到標題（登出）。遊玩暫停時可以重新開始或返回選歌。

### 2.6 歌曲

四首歌都有完整的譜面，**都可能拿來 demo**，所以都要用喇叭測過。新手先選生日快樂歌，它最簡單。

| 歌曲 | 來源 | 拍子 |
|---|---|---|
| 生日快樂歌 | 自己寫 MIDI 再合成音檔（旋律是公有領域） | **3/4 拍**，100 BPM，第 0 拍在 1.800 秒（前面是 3 拍預備倒數） |
| INMU KING | [YouTube](https://www.youtube.com/watch?v=RkcI7ase0H0) | 4/4 拍，133 BPM，第 0 拍在 1.830 秒 |
| APT. | [YouTube](https://www.youtube.com/watch?v=ekr2nIex040) | 4/4 拍，149 BPM，第 0 拍在 0.368 秒 |
| Attention | [YouTube](https://www.youtube.com/watch?v=nfs8NYg7yQM) | 4/4 拍，100 BPM，第 0 拍在 1.700 秒 |

- 四首歌的 BPM 都是固定的。
- INMU KING、APT.、Attention 剪到約 58–75 秒；生日快樂歌比較短，最後一個音符在第 29 秒。
- **音檔不進 git**，改放雲端硬碟共享，放到本機的 `assets/music/`。生日快樂歌的 `.mid` 原始檔可以 commit。

### 2.7 譜面格式

由 [tempobeat/shared/chart.py](../tempobeat/shared/chart.py) 讀取並驗證。範例見 [tests/fixtures/example_chart.json](../tests/fixtures/example_chart.json)。

```json
{
  "schema_version": 1,
  "title": "Happy Birthday",
  "artist": "Traditional",
  "audio": "happy_birthday.ogg",
  "bpm": 100,
  "beats_per_bar": 3,
  "offset_ms": 1200,
  "notes": [
    {"beat": -1, "type": "clap"},
    {"beat": 0,  "type": "clap"}
  ]
}
```

| 欄位 | 意義 |
|---|---|
| `audio` | `assets/music/` 底下的檔名 |
| `offset_ms` | 第 0 拍（第一個完整小節的第一拍）在音檔中的時間 |
| `beat` | 距離第 0 拍幾拍，可以是小數；**負數表示弱起拍** |
| `type` | 只能是 `clap` 或 `knock` |
| `artist` | 選填 |

- 載入後，遊戲端和介面端只會用到 `Note.time`（從音檔開頭起算的秒數），不直接處理拍數。
- 寫錯欄位名稱、出現 `reject` 類型、兩個音符在同一拍、音符落在音檔開始之前，一律報錯。

**譜面設計規則**（給新手、助教試玩，`tools/gen_chart.py` 會檢查）：
- 以四分音符為主；如果曲速較快，改成兩拍一個音符。原則是相鄰音符間隔 ≥ 約 0.5 秒。
- **拍手和敲擊互相切換時，至少間隔 1 拍**：手要在空中和敲擊板之間移動。
- 開頭 4 小節只有拍手。
- 例外：INMU KING、APT.、Attention 的譜面照真人錄下的打法製作，比較難，在原稿裡放寬了這些規則。只有生日快樂歌完全符合。

## 3. 系統架構

### 3.1 硬體

| 項目 | 規格 | 注意 |
|---|---|---|
| 遊戲主機 | 組員的筆電（x86-64，以 Windows 11 為準） | 遊戲直接在 Windows 上執行，**不要放進 WSL2 或 VM**，多一層音訊轉送會增加延遲和抖動。接上電源，電源模式設成最佳效能 |
| 伺服器 | Raspberry Pi 3B rev 1.2（1.2GHz 四核心、1GB RAM） | 跑周邊服務（§3.6）。**64-bit Raspberry Pi OS**（Docker 映像檔要有 arm64 版）；電源用 **5V/2.5A 以上**，用 `vcgencmd get_throttled` 檢查有沒有降頻 |
| 麥克風 | Razer Seiren V3 Mini（USB） | 接在**遊戲筆電**上。**超心型指向**：打擊位置要在麥克風正前方；**頂部有 tap-to-mute**：不要碰麥克風頂部，注意 LED 狀態；**內建避震**：敲擊聲主要靠空氣傳播，onset 門檻要實測調整；在 Windows 上選 **WASAPI** 裝置、48000 Hz，並關掉音訊增強（設定見 [recording.md](recording.md)） |
| 螢幕 | 筆電內建螢幕，或用 HDMI 外接 | 遊戲內部解析度 1280×720 |
| 音樂輸出 | 喇叭；3.5mm 有線耳機當備援 | 擺放位置和音量見 §3.5。**喇叭和耳機都不要用藍牙**，延遲太大 |
| 網路 | 手機熱點 | Pi 和筆電都連熱點；觀眾用手機連熱點看排行榜 |
| 敲擊板 | 自備木板或砧板 | 用膠帶在桌上標記麥克風、敲擊板和筆電的位置，錄資料和 demo 時都放在一樣的地方 |

### 3.2 Process 架構

```
Seiren V3 Mini ──USB──▶ 筆電：音訊 process（A、B）
                          sounddevice 擷取
                          → onset 偵測（能量法，tempobeat/audio/onset.py）
                          → 用 callback 的時間資訊和樣本位置回推 t
                          → 取 onset 後約 100ms → features.py → 分類器
                          │
                          │ multiprocessing.Queue：HitEvent(t, label, conf)
                          ▼
                        遊戲 process（C、D）pygame-ce，720p / 60fps
                          判定 → 計分 → 畫面
                          pygame.mixer 播放音樂 → 喇叭（耳機備援）
```

- 兩個 process 分開，是為了避免 Python 的 GIL 讓畫面卡頓影響 onset 偵測。
- 判定用的是事件裡的 `t`（onset 發生的時間），不是分類完成的時間。分類慢一點只會讓特效晚一點出現，不會影響判定。
- **onset 偵測器**：沿用 B 為分類器寫的串流版能量偵測器（A 同意，2026-12-17），放在 `tempobeat/audio/onset.py`。每 5 ms 算一次能量，比過去 2 秒的背景雜訊（第 20 百分位）高 20 dB、而且比前 20 ms 高 10 dB 才算一次 onset，兩次之間至少隔 120 ms（譜面最密的音符隔 150 ms，要留手速誤差的空間）。遊戲、`tools/segment.py`、`tools/live.py` 都用這一份；**改任何參數都要重新切片段、重新訓練分類器**。

### 3.3 時間基準

- 所有時間戳一律使用 `time.monotonic()`。它是整個系統共用的時鐘，跨 process 也能直接比較。
- **Windows 上要用 Python 3.13 以上。** 3.12 以前的 `time.monotonic()` 在 Windows 上每 15.6 ms 才更新一次，對 ±60 ms 的判定窗口來說太粗；3.13 起改用高精度時鐘。檢查方式：`python -c "import time; print(time.get_clock_info('monotonic'))"`，`resolution` 要遠小於 0.001。
- **不要使用 PortAudio 的 `inputBufferAdcTime`**，它在 Windows 上會晚 20–30 ms。打擊時間由 `tempobeat/audio/capture.py` 的 `SampleClock` 用樣本位置推算（[數據](results/2026-12-21_timestamp-bias-laptop.md)）。
- 遊戲端在呼叫 `pygame.mixer.music.play()` 的當下記錄 `song_start = time.monotonic()`。歌曲時間就是 `monotonic() - song_start`。
- **不要使用 `pygame.mixer.music.get_pos()`**，它不準。
- 輸出延遲、輸入延遲、玩家習慣性的搶拍或拖拍，全部由 **`audio_offset`** 這一個數字吸收。
- 先不做畫面偏移（螢幕顯示延遲），除非實測發現明顯對不上。

### 3.4 介面契約（`tempobeat/shared/`）

| 契約 | 檔案 | 內容 |
|---|---|---|
| 打擊事件 | [events.py](../tempobeat/shared/events.py) | `HitEvent(t: float, label: SoundLabel, conf: float)`，其中 `SoundLabel` ∈ {`clap`, `knock`, `reject`} |
| 譜面 | [chart.py](../tempobeat/shared/chart.py) | `load_chart(path) -> Chart`，`Chart.notes` 是依時間排序的 `Note(time, label, beat)` |
| 成績 | [score.py](../tempobeat/shared/score.py) | `ScoreReport(id, username, song, score, hit_rate, stars, max_combo, played_at)`，遊戲送到中央排行榜的一筆成績，見 §3.6 |

鍵盤模擬輸入也要產生同樣格式的 `HitEvent`（`conf=1.0`），讓遊戲端不必區分輸入來源。

### 3.5 音樂輸出：喇叭

- **demo 使用喇叭模式**（2026-12-21 決定），全場都聽得到音樂。耳機不再是主要方案，只當備援，遊戲程式不用改。
- 主要風險是麥克風會收到喇叭的聲音：
  - **音樂太大聲時，onset 偵測器會漏掉打擊。** [模擬結果](results/2026-12-19_speaker-music-simulation.md)：照 2026-12-18 錄音時的音量，拍手只抓到 49%、敲擊 64%；音樂再小 12 dB，命中率升到 82% 和 89%（60 ms 窗口、訓練時不含 bump 的模型）。這是混音模擬，不是實錄。
  - **延遲校正的節拍器也從喇叭播出。** 每一拍只採計最先配對到的打擊，節拍器聲如果被當成拍手，就會搶在玩家前面，校正值會錯。
- 做法：
  - 喇叭放在麥克風的側後方（超心型在約 120–130° 最不靈敏）。
  - 音量壓低到麥克風錄到的 INMU KING 峰值約 -38 dBFS，並確認玩家聽得清楚。
  - 位置用膠帶標記，音量記下來，之後不要再動。
  - demo 前照 §9 的清單檢查。
- 不做 echo cancellation，兩週內做不出穩定的即時版本。

### 3.6 周邊服務（Raspberry Pi）

原則：周邊服務是**加值**，不是遊戲的一部分。熱點斷線、Pi 沒開、容器掛掉時，筆電上照樣能玩，也能看本機排行榜。

#### 部署圖

所有連線都經過手機熱點（同一個私有網段）。簡報用的 draw.io 版是 [architecture.drawio](architecture.drawio)，在第 11–12 天依這張圖定稿。

```mermaid
flowchart LR
  subgraph LAPTOP["筆電：遊戲機"]
    direction TB
    MIC["USB 麥克風"] --> AUD["音訊 process<br/>onset、features、分類器"]
    AUD -- "HitEvent<br/>multiprocessing.Queue" --> GAME["遊戲 process<br/>pygame-ce：判定、畫面"]
    GAME --> LDB[("本機 SQLite<br/>帳號、成績")]
    LDB --> SYNC["同步執行緒"]
    GAME -- "FPS、事件延遲" --> CEXP["自訂 exporter :9101<br/>選做"]
    FW1["防火牆：只接受 Pi 連入 9101"]
  end
  subgraph PI["Raspberry Pi 3B：伺服器"]
    direction TB
    subgraph DOCKER["Docker Compose（開機啟動）"]
      NGINX["Nginx :80<br/>反向代理、rate limit"] --> API["成績 API"]
      API --> DB[("SQLite<br/>中央排行榜")]
      NGINX --> GRAF["Grafana"]
      GRAF --> PROM["Prometheus"]
    end
    NEXP["node_exporter :9100"]
    FW2["nftables：只開 22、80"]
  end
  PHONE["觀眾手機的瀏覽器"]
  DEV["開發者"]
  SYNC -- "HTTP POST /api/scores :80<br/>Bearer token" --> NGINX
  PROM -- ":9100" --> NEXP
  PROM -- "HTTP scrape :9101" --> CEXP
  PHONE -- "HTTP GET :80" --> NGINX
  DEV -- "SSH :22 金鑰登入<br/>rsync 部署、推送 .env" --> PI
```

#### 資料流

簡報用的 draw.io 版是 [flowchart.drawio](flowchart.drawio)，其中把判定展開成 §2.3 的各個步驟。

```mermaid
flowchart TD
  A["麥克風收音"] --> B["onset 偵測<br/>記下 t（time.monotonic）"]
  B --> C["features.py<br/>MFCC 統計、頻譜質心"]
  C --> D["分類器<br/>clap / knock / reject"]
  D --> E["HitEvent(t, label, conf)"]
  E --> F["判定<br/>PERFECT / GOOD / WRONG / MISS"]
  F --> G["結算<br/>分數、命中率、星數、combo"]
  G --> H[("筆電本機 SQLite<br/>synced = 0")]
  H --> I{"連得到伺服器？"}
  I -- "是" --> J["POST /api/scores<br/>ScoreReport"]
  J --> K[("Pi 的中央 SQLite")]
  K --> L["排行榜網頁"]
  J -- "成功" --> M["本機標記 synced = 1"]
  I -- "否" --> N["留在本機，稍後重試"]
  subgraph METRICS["監控"]
    P["Pi 的指標：CPU、記憶體、溫度<br/>遊戲的指標：FPS、事件延遲"] --> Q["Prometheus"] --> R["Grafana 儀表板"]
  end
```

#### 服務清單

| 服務 | 位置 | 負責 | 說明 |
|---|---|---|---|
| 成績 API | Pi，容器 | E | `POST /api/scores` 收成績；`GET /api/leaderboard?song=...` 給網頁用 |
| 排行榜網頁 | Pi，Nginx 提供靜態檔 | E | 手機瀏覽器打開 `http://<Pi 的 IP>/` |
| Nginx | Pi，容器，`:80` | E | 反向代理：`/api/` 轉到成績 API，`/grafana/` 轉到 Grafana；POST 有 rate limit |
| Prometheus、Grafana | Pi，容器 | A | 每 5 秒抓一次指標 |
| node_exporter | Pi，`:9100`，直接裝在系統上 | A | Pi 的 CPU、記憶體、溫度。只給同一台的 Prometheus 抓，不對熱點開放 |
| 自訂 exporter | 筆電，`:9101` | A（指標由 C 提供） | `tempobeat/game/metrics.py`，在遊戲 process 的背景執行緒提供 `/metrics`：遊戲 FPS、麥克風的 `HitEvent` 從 onset 到判定的延遲、各類聲音的次數。選做，筆電的 `.env` 有設定 `TEMPOBEAT_METRICS_PORT` 才會啟動。設定步驟見 [monitoring/README.md](../monitoring/README.md) |
| systemd unit | Pi | E（A 協助） | `tempobeat-server.service`：開機時執行 `docker compose up`；單一容器掛掉時，由 Compose 的 `restart` 設定重啟 |
| 部署腳本 | 開發者的電腦 → Pi | E | `deploy/`：用 SSH 金鑰登入，rsync `server/` 和 `monitoring/`、推送 `.env`、準備映像檔，再 `systemctl restart`。第一次設定的步驟，以及 `server/` 和 `monitoring/` 要符合的條件，見 [deploy/README.md](../deploy/README.md) |
| 防火牆 | 兩台都有 | A | Pi 用 nftables（`deploy/firewall/`），筆電用 Windows 防火牆，見下方 |

遊戲不由部署腳本安裝：在筆電上 `git pull` 後用 `python -m tempobeat` 啟動。

#### Pi 3B 的資源限制

Pi 3B 只有 1GB RAM，要同時跑系統、Nginx、成績 API、Prometheus 和 Grafana。2026-12-20 實測：關閉桌面、四個容器都在執行、沒有人使用時，**還剩約 450 MB 可用，不需要砍 Grafana**（[數據](results/2026-12-20_server-deploy-pi.md)）。

- 改動容器或映像檔版本之後要重新量，存進 `docs/results/`。用 `free -m` 和 `ps -eo rss,args --sort=-rss`，不要用 `docker stats`：Pi 的核心關掉了 memory cgroup，它量不到記憶體。不夠時先砍 Grafana，改用 Prometheus 內建的圖表（§7）。
- 映像檔都要有 `linux/arm64` 版。成績 API 的映像檔盡量小，在 Pi 上 build 會很慢。
- Prometheus 要設定資料保留期限（例如 2 天），避免寫滿 SD 卡。
- **Pi 不再執行遊戲**，桌面環境也不需要，可以關掉來省記憶體。

#### 成績同步：本機優先

- 結算時，遊戲先把成績寫進筆電本機的 SQLite（`tempobeat/game/leaderboard.py` 的 `LeaderboardStore`），本機排行榜立刻看得到。
- 背景執行緒（`tempobeat/game/score_sync.py`）把 `synced = 0` 的成績 POST 到伺服器：成功就標記為已同步（`1`）；失敗就留著，每 30 秒或下次結算時再試。**同步不能卡住遊戲主迴圈。**
- `synced = -1` 的成績不會送出，只留在本機排行榜：加入同步功能之前的舊成績，以及伺服器不接受的資料（413、422，或以前註冊的中文帳號）。
- 訪客的成績不存，所以也不會同步。
- 筆電的 `.env` 沒有設定 `TEMPOBEAT_SERVER_URL` 和 `TEMPOBEAT_API_TOKEN` 時不同步，啟動時會在終端機顯示原因，遊戲照常執行。
- 每筆成績帶一個遊戲端產生的 `id`（UUID），伺服器靠它去除重複，所以重送不會變成兩筆。
- 送出的資料格式是契約 `ScoreReport`（§3.4），**不包含密碼或密碼雜湊**。伺服器在容器裡，不能 import 遊戲的程式，所以 `server/api.py` 另外寫了一份相同的限制；修改時兩邊要一起改，`tests/test_server_api.py` 會檢查是否一致。
- 伺服器端要再驗證一次帳號名稱（`^[A-Za-z0-9_]{1,16}$`）和各數值的範圍，避免奇怪的資料出現在網頁上（例如 XSS）。

#### 寫入保護

- `POST /api/scores` 必須帶 `Authorization: Bearer <token>`。GET（看排行榜）不需要。
- token 由 E 產生，存在兩台機器的 `.env`，不進 git，也不寫在程式碼裡。Pi 上的 `.env` 由 SSH 部署腳本推送，擁有者是 `root`（由 systemd 啟動的 `docker compose` 讀取），權限 `600`；筆電上的 `.env` 由 E 直接交給負責 demo 筆電的組員。
- Nginx 對 POST 做 rate limit。
- 已知限制：熱點上跑的是明文 HTTP，同一個網段的人理論上可以側錄到 token。demo 用的是自己的熱點，我們接受這個風險，不做 HTTPS，報告裡會如實寫出來。

#### 防火牆

Pi 用原生的 nftables，規則寫在自己的 table（`inet tempobeat`），不使用 `flush ruleset`，以免清掉 Tailscale 或 Docker 的規則。筆電用 Windows 內建的防火牆。

| 主機 | 允許進入 | 備註 |
|---|---|---|
| Pi | `22/tcp`、`80/tcp`，只接受從 `wlan0` 進來的私有 IP | 其他預設拒絕，ping 和 mDNS（`pi.local`）除外。規則不寫死網段，換熱點不用改。另外允許從 Tailscale 連 `22/tcp`，方便遠端維護，demo 時也保留：只有我們 Tailscale 網路裡的裝置連得到，而且一樣要用 SSH 金鑰登入。規則檔：`deploy/firewall/pi.nft` |
| 筆電 | `9101/tcp`，只接受 Pi 的 IP | 有啟用自訂 exporter 才需要開；沒有就不用開任何 port。**先建立規則，再啟動遊戲。** Windows 跳出的「允許存取」視窗按允許，會對整個網段開放；按取消，會留下一條封鎖規則，它優先於允許規則，Pi 就連不進來 |

Pi 上有兩個和 Docker 有關的陷阱：

- **Docker 發布的 port 走 `forward`，`input` 的規則擋不到。** 所以只有 Nginx 可以發布 port（`80`），成績 API、Prometheus、Grafana 都不寫 `ports`，只在 Compose 的內部網路互連。`pi.nft` 另外有一個 `forward` chain，只放行從熱點進來的 `80`，不小心發布的其他 port 也連不到。
- **容器連到 Pi 本身要經過 `input`。** Prometheus 在容器裡抓 node_exporter 時，來源介面是 Docker 的 bridge，會被預設拒絕的規則擋下，所以 `pi.nft` 另外放行從 bridge（`br-*`）進來的 `9100/tcp`。

#### 熱點和 IP

- 手機熱點用 DHCP 分配 IP，每次 demo 的 IP 可能不一樣。筆電從 `TEMPOBEAT_SERVER_URL` 讀取 Pi 的位址；有啟用自訂 exporter 時，Pi 的 `.env` 也要在 `LAPTOP_IP` 寫筆電的 IP，筆電的防火牆規則要寫 Pi 的 IP。demo 前在 Pi 上用 `ip addr`、在筆電上用 `ipconfig` 各查一次並更新。
- 筆電可以先試 `http://pi.local`（mDNS），能用就不必每次改 IP。有的手機熱點會擋 mDNS，要在 demo 用的熱點上測過。
- `pi.local` 會同時查到 IPv6 和 IPv4。Pi 的防火牆只接受 `fe80::/10` 的 IPv6，所以成績同步優先用 IPv4；先試公開的 IPv6 會等到逾時，每筆慢 5 秒。
- 區網 DNS（dnsmasq）是選做項目，見 §5。

## 4. 分類器與資料

### 4.1 模型

- 第一版：onset 後約 50–100ms 的 **MFCC 統計特徵**（平均值、標準差）加上頻譜質心，配 **Random Forest 或 SVM**（scikit-learn）。
- 評估方式：**留一人驗證**，拿某位組員的資料當測試集、其他人的資料訓練。目標準確率 ≥ 95%。
- 升級成小型 CNN 的條件：留一人驗證低於 95%，**而且** CNN 通過遊戲筆電上的延遲測試。兩個都滿足才換。
- 特徵擷取只寫在 **`tempobeat/classifier/features.py`** 一份，訓練和推論（遊戲）共用。只用 numpy 實作，遊戲執行時不能用 librosa。
- **scikit-learn 版本在訓練用的電腦和遊戲筆電上必須完全相同**，否則用 joblib 存的模型可能載入失敗，或者默默算出不同的結果。

### 4.2 資料收集

- **用遊戲筆電加 Seiren 錄音**，擺放位置和 demo 時一樣（照膠帶標記），使用自備的敲擊板。流程見 [recording.md](recording.md)。
- **現有的訓練資料是用 Pi 加 Seiren 錄的**（2026-12-18，大多是 ALSA 音量 20%）。麥克風相同，但作業系統的音量和音效處理不同，所以另外在筆電上驗證過現有的模型（2026-12-21 確認完成，數據待補進 `docs/results/`）。
- **不再補錄說話聲和笑聲。** 已知限制：在[模擬測試](results/2026-12-19_speaker-music-simulation.md)中，能觸發 onset 的說話聲約有三分之一被當成打擊，笑聲沒有單獨測過。demo 時請旁邊的人在遊玩中保持安靜（§9）。
- **分段錄音標記**：每段錄 1 分鐘，整段只做一種動作。之後用**跟遊戲裡同一個 onset 偵測器**離線切出片段，片段沿用整段的標籤，不需要人工逐一標記。
- 檔名包含錄音者代號，方便做留一人驗證，例如 `data/raw/{person}_{label}_{session}.wav`。筆電錄的放 `data/raw_laptop/`，不和 Pi 錄的混在一起。
- 資料量：
  - 每位組員拍手 150 下、敲擊 150 下，力道要有輕有重。
  - 拒絕類：說話、笑聲、咳嗽、滑鼠鍵盤聲、碰到桌子的聲音，以及喇叭播放歌曲但沒有打擊的錄音。
- 資料增強：音量縮放、混入背景噪音、小幅時間平移。
- 錄音資料放雲端硬碟，**不進 git**（`data/` 已在 `.gitignore` 裡）。

## 5. 範圍

| 必須完成 | 加分項（第 2 週有空才做） | 不做 |
|---|---|---|
| 4 首歌和譜面、選歌畫面、2 類加拒絕類分類器、判定、combo 和分數、視覺回饋、偵測指示器、結算畫面、延遲校正、鍵盤備援、**做得漂亮的介面**、喇叭模式、帳號和本機排行榜、**周邊服務**（§3.6）：中央排行榜加同步、SSH 部署加 systemd、防火牆、監控（node_exporter 加 Prometheus） | 更華麗的特效、自訂 exporter、Grafana 儀表板、排行榜網頁美化、NFS、區網 DNS | 設定頁、多人模式、譜面編輯器、自動產生譜面、echo cancellation、在 Pi 上執行遊戲、LDAP、Mail、HTTPS |

**介面要做漂亮，但不能影響幀率**（demo 的筆電不一定有獨立顯示卡，同時還要跑音訊 process）：特效（光暈、判定文字）全部預先算好，存成 PNG 或 sprite sheet；執行時只貼圖，不即時算模糊或漸層。效果靠統一的配色、好的字型和 easing 動畫來營造。

## 6. 分工

角色分配等組員專長確定後再指定。**錄資料是全員任務**，由 B 負責協調。

| 角色 | 資料夾 | 負責範圍 |
|---|---|---|
| A. 音訊與系統 | `tempobeat/audio/`、`deploy/firewall/`、`monitoring/` | 筆電上的 Seiren 和音訊設定（WASAPI）、Pi 的系統安裝、鎖定 Python 和套件版本、音訊 process、onset 偵測、時間戳回推、第 1–3 天的硬體實驗；防火牆、node_exporter、自訂 exporter、Prometheus 和 Grafana；協助建立 Pi 上的專用使用者和 systemd unit |
| B. 機器學習 | `tempobeat/classifier/`、`tools/record.py`、`tools/segment.py`、`tools/train.py` | 錄音流程、切片段、`features.py`、訓練、留一人驗證、遊戲筆電上的推論 |
| C. 遊戲邏輯 | `tempobeat/game/` | 主迴圈、譜面時間軸、判定（**要寫單元測試**）、計分、校正邏輯、鍵盤模擬輸入、帳號和本機排行榜、成績同步（背景執行緒、離線暫存後補送）、輸出 FPS 和延遲指標 |
| D. 介面與美術 | `tempobeat/ui/`、`assets/` | 美術方向、sprite、各畫面、偵測指示器、動畫 |
| E. 整合與內容 | `charts/`、`tools/gen_chart.py`、`server/`、`deploy/` | 歌曲剪輯、生日快樂歌 MIDI、BPM 和偏移量量測、譜面、每天在遊戲筆電上測 main、每天部署伺服器到 Pi、效能分析、demo 腳本、報告；Docker Compose（Nginx、成績 API、中央 SQLite）、排行榜網頁、SSH 部署腳本、systemd unit、架構圖（全組審） |

## 7. 時程

第 1–7 天的內容是角色對調前的安排，保留當紀錄。

| 天 | 內容 |
|---|---|
| 1 | 建好 repo 骨架（本文件和 `shared/` 契約）、鍵盤模擬輸入、Pi 開始重灌、鎖定版本並寫好 `requirements.txt` |
| 1–3 | **硬體實驗**（A、B）：<br>• Seiren 支援的取樣率<br>• `pygame.mixer` 啟動延遲：連播 10 次，抖動要 < 10ms，否則改用 sounddevice 播放<br>• **在 Pi 上同時跑畫面、擷取、推論的端到端延遲和 CPU 使用率**<br>• 喇叭可行性（兩首歌）<br>• 有沒有降頻<br>**第 3 天決定喇叭模式做不做** |
| 2–4 | 全員錄資料 |
| 4–6 | 分類器 v1 和留一人驗證 |
| 1–7 | 遊戲邏輯和介面，用鍵盤輸入開發 |
| 8–10 | 在遊戲筆電上整合真實音訊、校正、調參數 |
| 11–12 | 打磨；喇叭模式（2026-12-21 決定採用）在這段完成；第 12 天錄**備份影片** |
| 13–14 | **程式碼凍結**，只修 bug；排練 demo、準備繳交物 |

**周邊服務（2026-12-18 加入，demo 日期和凍結日都不變）：**

| 天 | 內容 |
|---|---|
| 6–7 | 全組同意 `ScoreReport` 契約（PR 2）；E 做出 Docker Compose 骨架（Nginx 加一個只回 200 的 API）和 SSH 部署腳本；A 在 Pi 上建立專用使用者和 systemd unit 的雛形 |
| 8–10 | 和「在遊戲筆電上整合」同時進行：筆電和 Pi 連上熱點跑端到端，玩完一首歌，Pi 的排行榜網頁上出現成績；C 完成同步和離線補送；A 設好防火牆和 node_exporter |
| 11–12 | Grafana 儀表板、排行榜網頁美化、**draw.io 架構圖定稿**；第 12 天錄備份影片時，把排行榜和監控也錄進去 |

**角色對調（2026-12-20 加入，demo 日期和凍結日都不變），在第 8–10 天完成：**

| 負責 | 內容 |
|---|---|
| A | 在筆電上重做硬體實驗：Seiren 的 WASAPI 設定、`pygame.mixer` 啟動抖動、端到端延遲。在 Pi 上安裝新的 `deploy/firewall/pi.nft`，然後重做[防火牆驗收](results/2026-12-20_firewall-pi.md) |
| B | 在筆電上錄一小份測試集，驗證現有的模型，決定要不要重錄（§4.2） |
| C | 成績同步改從筆電送到 Pi |
| E | 依 [deploy/README.md](../deploy/README.md) 設定 Pi：移除舊的 `tempobeat.service`，安裝 Docker 和 `tempobeat-server.service`；寫 `server/`；在 Pi 上量記憶體（§3.6） |

Pi 已在 2026-12-20 換成新架構，`server/` 和 `monitoring/` 都已部署並通過驗收，見[部署結果](results/2026-12-20_server-deploy-pi.md)。遊戲端的成績同步也已完成：在筆電的 Docker 上測過斷線補送；2026-12-20 到 21 日在筆電上玩的 6 筆成績都成功送到 Pi，Pi 重開機後成績還在。

B 的模型驗證已完成（§4.2）。A 的硬體實驗還缺 `pygame.mixer` 啟動抖動的紀錄。

- **遊戲核心永遠比周邊服務優先。** 助教試玩的體驗才是主要評分項目。
- 進度落後時，依序砍掉：(1) 自訂 exporter，只留 node_exporter；(2) Grafana，改用 Prometheus 內建的圖表；(3) 排行榜網頁美化，只留純 HTML 表格。**防火牆和 SSH 部署不砍。**

實驗數據（延遲抖動、喇叭實驗、混淆矩陣、留一人驗證準確率）從第 1 天起就存進 `docs/results/`。報告和 demo 時回答老師的提問都用得上。

## 8. 開發流程

- 每人在自己的 feature 分支上開發，用小 PR 合回 main。
- **main 必須隨時能在遊戲筆電上執行。** E 每天在遊戲筆電上測一次 main，並用 `deploy/` 的腳本把伺服器部署到 Pi，壞了當天修好。
- 第 13 天起只接受修 bug 的 PR。
- agent 規則寫在 [AGENTS.md](../AGENTS.md)。`CLAUDE.md` 只有一行 `@AGENTS.md`，所以兩份規則永遠一致。
- 執行測試：`python -m pytest`

## 9. Demo 準備

- 遊戲筆電：桌面放一個啟動捷徑。關掉睡眠、螢幕保護、通知和自動更新。
- Pi：接上電源就自動啟動所有服務（§3.6）。
- 不準備備用筆電和備用 SD 卡，所以**備份影片一定要錄**，並在筆電以外的地方也存一份。
- 要帶的東西：遊戲筆電和電源、Pi 和足瓦數的電源、麥克風、喇叭和線材、有線耳機（備援）、敲擊板、膠帶、開熱點的手機。
- demo 前檢查清單：
  - 麥克風 LED 不是靜音狀態。
  - 麥克風、喇叭、敲擊板和筆電對準膠帶標記。
  - 麥克風音量和驗證模型時相同，音訊增強是關閉的；喇叭音量調到事先標記的值。
  - **喇叭的聲音不會被當成打擊**（§3.5）：校正時整輪都不拍手，遊戲應該要求重新校正，不能直接進入歌曲；再播放要 demo 的歌、不打擊，偵測指示器不應該常常出現 `CLAP` 或 `KNOCK`。
  - Pi 和筆電都連上熱點；確認兩台的 IP，必要時更新 `TEMPOBEAT_SERVER_URL`、`LAPTOP_IP` 和筆電的防火牆規則（步驟見 [monitoring/README.md](../monitoring/README.md)）。
  - Pi 的時間正確（`timedatectl`）。Pi 3B 沒有電池供電的時鐘，開機後要連上網路才會校時；時間不對，Grafana 會看不到資料。
  - Pi 上 `docker compose ps` 全部是 running；手機打得開排行榜網頁；Grafana 有資料。
  - 先由一位組員完整玩一遍，確認正常，並且確認成績有同步到中央排行榜。
- 助教上場流程：10 秒說明玩法 → 登入或註冊 → 15 秒校正 → 開始遊玩。可以準備一個 demo 用的帳號，讓助教不想註冊時直接用。
- 遊玩中請觀眾保持安靜，不要跟著拍手：麥克風會把旁邊的拍手聲和部分說話聲當成玩家的打擊。
- 備援：麥克風出問題時改用鍵盤（誤判太多時按 S 關掉麥克風）；熱點或 Pi 出問題時，遊戲照玩，只看筆電上的本機排行榜；喇叭的聲音一直造成誤判時，先調低音量，再不行就改用耳機，並重新做延遲校正；遊戲筆電出問題時，用別台電腦播放備份影片。

## 10. 待定事項

| 項目 | 負責人 | 預設 |
|---|---|---|
| 角色指派 | 全組 | 等組員專長確定 |
| 繳交物 | 全組 | 先假設是現場 demo 加報告或簡報 |
| 哪一台筆電當遊戲主機 | 全組 | 選定後不要再換：延遲、麥克風音量都跟著筆電走 |
| 喇叭的擺放位置和音量 | A、B | 依 §3.5 在現場試，決定後用膠帶標記位置、記下音量 |
| demo 的熱點用哪支手機 | E | 2026-12-20 測試用的熱點可以用 `pi.local`。換手機的話要重測，見 §3.6 |

## 11. 與課程的對應

本專案是 LSA（Linux 系統管理）課程的期末專題。課程共筆：<https://hackmd.io/@ncnu-opensource/book>。

| 課程章節 | 在本專案的哪裡 | 負責 |
|---|---|---|
| Linux 安裝、基礎指令 | Pi 安裝 64-bit Raspberry Pi OS 當伺服器；部署和排錯用 `journalctl`、`systemctl`、`ss`、`ip` | A、E |
| FHS | Pi 上的檔案擺放：`docker-compose.yml` 和伺服器程式放 `/opt/tempobeat/`，設定和 `.env` 放 `/etc/tempobeat/`，systemd unit 放 `/etc/systemd/system/`，中央排行榜的資料庫放 `/var/lib/tempobeat/` | E |
| 使用者與權限 | Pi 上的專用使用者 `tempobeat`：沒有 sudo，也**不加入 `docker` 群組**（加入就等於有 root 權限）。成績 API 的容器以這個使用者的 UID 執行，只能寫 `/var/lib/tempobeat/`；`.env` 權限 `600`；最小權限原則 | A、E |
| SSH、遠端連線與傳輸 | 金鑰登入、關掉密碼登入；用 rsync 部署，透過 SSH 推送 `.env` | E |
| TCP/IP | 熱點網段和 DHCP；部署圖上每條連線都標出 port 和協定 | E |
| Firewall | Pi 用 nftables，預設拒絕進入、只開必要的 port；處理 Docker 發布的 port 不經過 `input` 的問題；筆電只對 Pi 開放 `9101` | A |
| Web server | Nginx：靜態排行榜網頁、反向代理到 API 和 Grafana、rate limit | E |
| Docker、Docker Compose | Pi 上的 Nginx、成績 API、Prometheus、Grafana | E、A |
| Monitoring | node_exporter、自訂 exporter、Prometheus、Grafana；觀察 Pi 3B 的 CPU、記憶體、溫度，以及遊戲的 FPS | A |
| 資訊安全 | 密碼用 PBKDF2 加鹽雜湊、只存在遊戲筆電上；寫入要帶 token；伺服器端驗證輸入，防止 XSS；明文 HTTP 的已知限制（§3.6） | C、E |
| DNS | 選做：用 dnsmasq 提供區網名稱 | E |
| NFS | 選做 | — |
| LDAP、Mail | 不做：對這個遊戲沒有實際用途 | — |
