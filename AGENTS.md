# AGENTS.md

給所有 AI agent（Claude Code、Codex、Cursor……）的專案規則。`CLAUDE.md` 會匯入本檔，**規則只寫在這裡**。
完整的設計和背景理由見 [docs/DESIGN.md](docs/DESIGN.md)。動手前先讀它。

## 專案

TempoBeat：在筆電上執行的節奏遊戲，玩家用拍手和敲擊板打音符。音訊 process 負責 onset 偵測和分類；遊戲 process 用 pygame-ce 處理判定和畫面。兩個 process 透過 `multiprocessing.Queue` 傳遞 `HitEvent`。
另外有一台 Raspberry Pi 3B 當伺服器，用 Docker Compose 跑**周邊服務**（中央排行榜、監控），和筆電透過手機熱點連線（見 DESIGN §3.6）。
2026-12-20 起筆電和 Pi 的角色對調：遊戲原本在 Pi 上執行，實測後硬體不足，改到筆電。看到程式註解或舊的 `docs/results/` 寫「在 Pi 上執行遊戲」時，以本檔和 DESIGN 為準。

## 硬性規則

1. **遊戲核心在筆電上獨立執行**（以 Windows 11 為準，不放進 WSL2 或 VM）：音訊、onset、分類、判定、畫面、帳號和本機排行榜都在筆電上，**不依賴網路**。周邊服務跑在 Pi 3B 上（64-bit Raspberry Pi OS、1GB RAM、CPU 很弱，映像檔要有 arm64 版）；連不到伺服器時，遊戲必須照常運作。
2. **遊戲端的 Python 最低版本是 3.12**（scikit-learn 1.10.0 的要求），不要使用 3.13 以後才有的語法，例如型別參數預設值（PEP 696）、t-string（PEP 750）。**在 Windows 上執行要用 3.13 以上**，因為更舊的版本 `time.monotonic()` 解析度只有 15.6 ms（見 DESIGN §3.3）。伺服器端（`server/`）跑在容器裡，Python 版本由 Dockerfile 鎖定。
3. **遊戲使用 `pygame-ce`**，不是 `pygame`。
4. **遊戲執行時的程式（`tempobeat/`）不能 import** `librosa`、`numba`、`torch`、`tensorflow`。特徵用 numpy 實作，訓練和遊戲才會算出一樣的結果。
5. **時間戳一律使用 `time.monotonic()`。** `HitEvent.t` 是打擊實際發生的時間（從 callback 的時間資訊加上樣本位置回推），不是分類完成的時間。不要使用 `pygame.mixer.music.get_pos()`。
6. **`tempobeat/shared/` 是全組的介面契約。** 沒有人類組員明確同意，不要修改。修改時要同時更新 `docs/DESIGN.md` 和 `tests/test_shared_contracts.py`。
7. **特徵擷取只寫在 `tempobeat/classifier/features.py`**，訓練和推論都呼叫它。不能另外寫一份。
8. **每一次打擊都不播音效**，回饋只用視覺呈現（見 DESIGN §2.4）。
9. **遊戲繪圖要省**，筆電不一定有獨立顯示卡：內部解析度 720p 以下；光暈和模糊這類特效要預先算好存成圖檔，不能每一幀即時計算。
10. **不要 commit 音檔或錄音資料**（`assets/music/` 的音檔、`data/`）。生日快樂歌的 `.mid` 原始檔可以 commit。
11. 美術方面做出自己的視覺識別，不要模仿任何現有音遊的外觀或素材。
12. **加入外部素材（字型、圖片、音效）時，要在同一個 PR 裡登記到 `assets/CREDITS.md`**，寫明來源和授權。只能用允許再散布的素材（例如 CC0、CC BY、SIL OFL）。專案本身是 MIT 授權（見 `LICENSE`）。
13. **secret 不進 git。** 成績同步用的 token 等 secret 放在 `.env`（已列在 `.gitignore`）；Pi 上的 `.env` 透過 SSH 部署，權限設為 `600`。密碼只在遊戲筆電本機做雜湊比對，**不會傳到伺服器（Pi）**。

## 資料夾與負責人

只修改你被指派的範圍。需要動到別人的資料夾時，先告知負責的人類組員。

| 資料夾 | 角色 |
|---|---|
| `tempobeat/shared/` | 全組（契約） |
| `tempobeat/audio/` | A 音訊與系統 |
| `tempobeat/classifier/`、`tools/record.py`、`tools/segment.py`、`tools/train.py` | B 機器學習 |
| `tempobeat/game/` | C 遊戲邏輯 |
| `tempobeat/ui/`、`assets/` | D 介面與美術 |
| `charts/`、`tools/gen_chart.py`、`server/`、`deploy/`（`deploy/firewall/` 除外） | E 整合與內容 |
| `deploy/firewall/`、`monitoring/` | A 音訊與系統 |

## 測試

- 執行方式：`python -m pytest`
- 改到判定邏輯（`tempobeat/game/`）時，必須新增或更新單元測試，並確認全部通過。
- 改到 `tempobeat/shared/` 時，`tests/test_shared_contracts.py` 必須全部通過。

## 版本控制

- 在 feature 分支上開發，用小 PR 合回 main。**main 必須隨時能在遊戲筆電上執行。**
- 套件版本鎖在 `requirements.txt`。**scikit-learn 在訓練用的電腦和遊戲筆電上必須是同一個版本。** 伺服器端的套件另外鎖在 `server/requirements.txt`。
- 實驗數據（延遲、混淆矩陣、準確率）存進 `docs/results/`。

## 語言

文件和註解使用繁體中文或英文；程式碼的識別字使用英文。
