# TempoBeat

用**拍手**和**敲擊**來玩的節奏遊戲，在筆電上執行，並用 Raspberry Pi 3B 當排行榜和監控的伺服器。

## 專案簡介
- **怎麼玩**：音符分成拍手和敲擊兩種，沿著上下兩條軌道由右往左移動。玩家要在音符到達判定線時，用正確的動作打出聲音，時間和動作都對才算命中。
- **怎麼運作**：USB 麥克風收音後，程式先找出打擊發生的時間，再用機器學習分類器判斷是拍手、敲擊，還是說話聲之類的雜音。
- **設計原則**：遊戲核心都在筆電上執行，沒有網路也能玩。中央排行榜和監控是另外跑在 Raspberry Pi 上的周邊服務（開發中）。
- **專案背景**：LSA（Linux 系統管理）課程的期末專題。

## 使用資源
- **硬體設備**：
  - 筆電（Windows 11）：執行遊戲
  - Razer Seiren V3 Mini USB 麥克風，接在筆電上
  - 敲擊板（塑膠盒）
  - Raspberry Pi 3B（1 GB RAM，使用 5V/2.5A 以上的電源）和手機熱點：用於周邊服務，只玩遊戲不需要
- **開發與遠端環境**：
  - 筆電：Python 3.13 以上
  - Pi：64-bit Raspberry Pi OS、Docker
  - 版本控制：Git、GitHub
  - 部署伺服器到 Pi：SSH，步驟見 [deploy/README.md](deploy/README.md)
  - AI agent 輔助開發，規則見 [AGENTS.md](AGENTS.md)
- **軟體與影像資源**：
  - Python 套件：版本鎖定在 [requirements.txt](requirements.txt)
  - 角色和道具圖片：用 Google Gemini 生成，再人工去背
  - 字型：Noto Sans TC
  - 圖表：draw.io
  - 素材的來源和授權見 [assets/CREDITS.md](assets/CREDITS.md)

## 技術概覽（Existing Library/Software）
- **[sounddevice](https://python-sounddevice.readthedocs.io/)**：讀取麥克風的聲音，並提供推算打擊時間所需的時間資訊。
- **[NumPy](https://numpy.org/)**：偵測打擊（onset），並計算分類用的特徵（MFCC 統計值和頻譜質心）。
- **[scikit-learn](https://scikit-learn.org/)**：訓練和執行 SVM 分類器，把聲音分成 `clap`（拍手）、`knock`（敲擊）和 `reject`（雜音）。
- **[pygame-ce](https://pyga.me/)**：遊戲畫面、鍵盤輸入和音樂播放。
- **multiprocessing**（Python 內建）：把音訊和遊戲分成兩個 process，畫面卡頓時不會影響打擊偵測。
- **SQLite**（Python 內建）：儲存帳號和本機排行榜。
- **周邊服務**：Docker Compose、Nginx、Prometheus、Grafana、systemd、nftables。

## 執行流程
- **環境與硬體準備**：接上麥克風，擺好麥克風和敲擊板，確認麥克風沒有靜音，再啟動遊戲。
- **觸發**：
  1. 登入或註冊帳號，也可以用訪客身分遊玩（成績不會存進排行榜）。
  2. 選一首歌。
  3. 跟著節拍器拍手約 15 秒，程式會算出延遲並自動補償。
  4. 音樂開始後，跟著音符拍手或敲擊。
- **狀態回饋與結束流程**：
  - 每次打擊都會顯示判定結果，以及分類器的判斷和信心度，例如 `CLAP (0.93)`。
  - 所有音符判定完後進入結算畫面，顯示分數、命中率、星數和最大 combo，並把成績存進排行榜。

| 判定 | 條件 | 結果 |
|---|---|---|
| PERFECT | 動作正確，誤差在 ±60 ms 內 | 加分，combo 加 1 |
| GOOD | 動作正確，誤差在 ±60 到 ±120 ms 之間 | 加分（比 PERFECT 少），combo 加 1 |
| WRONG | 時間正確，但動作錯誤 | combo 歸零 |
| MISS | 超過 120 ms 都沒打到 | combo 歸零 |

附近沒有音符時的空打，以及被判斷為雜音的聲音，都不會扣分。

## 系統架構、流程圖
> 兩張圖畫的是完整設計。遊戲已經可以玩；Pi 上的排行榜和監控已經部署；遊戲 FPS 和事件延遲的監控已經寫好，還沒有在熱點上對 Pi 測過。

- **系統架構**：筆電上有音訊和遊戲兩個 process，Pi 用 Docker Compose 執行排行榜和監控，兩台機器透過手機熱點連線。

  ![TempoBeat 系統架構圖](docs/architecture.drawio.svg)

- **流程圖**：從收音、分類、判定，到結算和成績同步。

  ![TempoBeat 流程圖](docs/flowchart.drawio.svg)

詳細說明見 [docs/DESIGN.md](docs/DESIGN.md) 第 3 節。

## 用法
### 安裝
在 Windows 上需要 Python 3.13 以上（更舊的版本計時不夠精確，會影響判定）。以下是 PowerShell 的指令：

```powershell
git clone https://github.com/Yanzh-Ho/TempoBeat.git
cd TempoBeat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
```

在 Linux 上需要 Python 3.12 以上：先執行 `sudo apt install libportaudio2`，並把啟動虛擬環境的指令換成 `source .venv/bin/activate`。

以下檔案不在 git 裡，要向組員索取：

| 檔案 | 放在哪裡 | 沒有的話 |
|---|---|---|
| 歌曲音檔：`happy_birthday.ogg`、`attention.ogg`、`apt.ogg`、`inmu_king.ogg` | `assets/music/` | 缺少音檔的歌不能玩 |
| 分類器模型：`classifier.joblib` | `data/models/` | 只能用鍵盤玩 |

### 啟動遊戲

```powershell
python -m tempobeat --device "Seiren WASAPI"   # 使用 Seiren 麥克風
python -m tempobeat                            # 使用系統預設的麥克風
python -m tempobeat --keyboard                 # 不開麥克風，只用鍵盤
```

Windows 會把同一支麥克風列成好幾個裝置，所以名稱要加上 `WASAPI`，只寫 `Seiren` 會因為符合多個裝置而失敗。第一次使用前，先依 [docs/recording.md](docs/recording.md) 關閉音訊增強並設定麥克風音量。

### 把成績送到中央排行榜（選用）
把 `deploy/laptop.env.example` 複製成 repo 根目錄的 `.env`，填入 Pi 的位址和 token（向組員索取），再重新啟動遊戲。登入帳號玩完一首歌，成績會在背景送到 Pi，手機打開 `http://<Pi 的 IP>/` 就看得到。連不上時成績留在本機，之後會自動補送。

要在 Grafana 上看遊戲的 FPS 和事件延遲，另外照 [monitoring/README.md](monitoring/README.md) 設定。

### 操作方式

| 畫面 | 拍手或敲擊 | 鍵盤 |
|---|---|---|
| 標題 | 連敲兩下：開始 | Enter |
| 登入 | 不支援 | 輸入帳號密碼後按 Enter；Tab 切換欄位；F1 切換登入和註冊；Esc 以訪客身分遊玩 |
| 選歌 | 拍手：下一首；敲一下：上一首；連敲兩下：確定 | 方向鍵選歌，Enter 確定，L 看排行榜，A 登入 |
| 延遲校正 | 跟著節拍器拍手或敲擊 | F 或 J，Esc 或 P 暫停（暫停後 R 重新校正，Q 回到選歌，M 回到標題並登出） |
| 遊玩 | 拍手、敲擊 | F 拍手，J 敲擊，Esc 或 P 暫停 |
| 結算 | 連敲兩下：回到選歌 | Enter 回到選歌，L 看排行榜 |

除了登入畫面，隨時可以按 S 開關麥克風。麥克風誤判太多時，可以關掉它，改用鍵盤玩。

## 參考文獻
- **課程共筆**：[LSA 課程筆記](https://hackmd.io/@ncnu-opensource/book)
- **音訊輸入**：[python-sounddevice 文件](https://python-sounddevice.readthedocs.io/)
- **分類器**：[scikit-learn：Support Vector Machines](https://scikit-learn.org/stable/modules/svm.html)
- **遊戲開發**：[pygame-ce 文件](https://pyga.me/docs/)
- **多 process 溝通**：[Python multiprocessing 文件](https://docs.python.org/3/library/multiprocessing.html)

## 開發文件
- **設計文件**：[docs/DESIGN.md](docs/DESIGN.md)
- **錄音流程**：[docs/recording.md](docs/recording.md)
- **實驗數據**：[docs/results/](docs/results/)
- **給 AI agent 的規則**：[AGENTS.md](AGENTS.md)
- **執行測試**：先用 `python -m pip install pytest` 安裝 pytest，再執行 `python -m pytest`
- **預覽畫面**：`python -m tempobeat.ui`，不開麥克風，並跳過延遲校正
- **重新訓練分類器**：把錄音放進 `data/raw/`，依序執行 `python tools/segment.py` 和 `python tools/train.py`
- **修改譜面**：編輯 `charts/src/` 的原稿，再執行 `python tools/gen_chart.py charts/src/<歌名>.txt`

## 授權
[MIT](LICENSE)。外部素材沿用各自原本的授權，見 [assets/CREDITS.md](assets/CREDITS.md)。
