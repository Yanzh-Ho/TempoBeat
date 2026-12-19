# 分類器 v0：第一次 Pi 組內錄音（5 人）

- 日期：2026-12-17
- 負責：B
- 結論先講：**clap 和 knock 換人也分得開（留一人驗證 99.8%）；但這個數字完全沒有測到 reject**。今天的 reject 只有 23 段，而且全部固定放在訓練集，另外補測時大多數被當成 clap。目前的模型還不能擋雜音，下一批要優先補 Pi 上的 reject。

## 條件

| 項目 | 內容 |
|---|---|
| 錄音 | **Pi 3B** + **GM303 USB 麥克風**（`GM303: USB Audio (hw:2,0)`，ALSA 增益 50%），48 kHz。**不是 DESIGN 和 recording.md 寫的 Seiren V3 Mini** |
| 錄音者 | p1–p5 五人，每人 clap 1 段、knock 1 段（各 60 秒）；reject 由全組錄 8 段 `team_reject_mixed`（60 秒，聲音種類沒有分開標記） |
| 切片段 | `tempobeat/audio/onset.py`（B 寫的能量 onset 偵測器，A 已同意當正式版，參數和 12-14 相同） |
| 特徵 | `features.py`：峰值正規化後的 MFCC 0–12 平均和標準差 + 頻譜質心，共 28 維，onset 前 10 ms 到後 90 ms |
| 評估 | 留一人驗證（leave-one-person-out）：p1–p5 輪流當測試集；`team` 的錄音一律留在訓練集 |
| 訓練 | 筆電，scikit-learn 1.10.0、Python 3.14 |
| 模型 | `data/models/classifier.joblib`：SVM（RBF），全部資料重訓，有音量正規化，窗口 90 ms |

資料：1612 段（clap 637、knock 952、reject 23）。reject 8 段錄音總共只切出 23 段，其中 `mixed-03`、`mixed-07` 一段都沒有，所以模型實際用到 16 段錄音。

各段錄音（峰值是每段打擊峰值的中位數）：

| 錄音者 | clap 段數 | clap 峰值 | knock 段數 | knock 峰值 |
|---|---|---|---|---|
| p1 | 168 | -13.1 dBFS | 197 | -12.3 dBFS |
| p2 | 132 | -18.6 dBFS | 187 | -22.5 dBFS |
| p3 | 107 | -15.9 dBFS | 167 | -17.3 dBFS |
| p4 | 108 | -15.5 dBFS | 227 | -17.7 dBFS |
| p5 | 122 | -11.3 dBFS | 174 | -17.5 dBFS |

## 結果

留一人驗證（只含 clap 和 knock，見觀察 1）：

| 模型 | balanced accuracy | clap recall | knock recall | reject recall |
|---|---|---|---|---|
| Random Forest | 99.5% | 99.1% | 99.9% | 沒測到 |
| **SVM（RBF）** | **99.8%** | 99.5% | 100.0% | 沒測到 |

SVM 混淆矩陣（列：真實，欄：預測）：

| | clap | knock | reject |
|---|---|---|---|
| clap | 634 | 3 | 0 |
| knock | 0 | 952 | 0 |

錯的 3 段都是 `p2_clap_01` 被當成 knock（RF 是 p2 clap 錯 6 段、p4 knock 錯 1 段）。

筆電上單一打擊耗時：特徵 0.63 ms + 推論 0.78 ms（比 12-14 量到的高，可能是筆電當時負載不同）。**Pi 3B 上還沒實測。**

### 補充檢查（不是 `train.py` 的輸出）

`train.py` 不會評估 reject，所以另外做了兩個檢查：

**A. 留一段 reject 錄音驗證**（SVM，其他資料全部拿去訓練）：23 段只有 9 段判對，**14 段被當成 clap**（recall 39%）。樣本很少，只能看方向。

| 錄音 | 段數 | 判成 reject | 判成 clap |
|---|---|---|---|
| mixed-01 | 3 | 2 | 1 |
| mixed-02 | 8 | 1 | 7 |
| mixed-04 | 2 | 1 | 1 |
| mixed-05 | 4 | 4 | 0 |
| mixed-06 | 1 | 1 | 0 |
| mixed-08 | 5 | 0 | 5 |

**B. 用今天的模型分類 12-14 筆電（Seiren）的錄音**：麥克風不同，所以不能當成準確率，只用來看模型怎麼處理沒看過的雜音。

| 真實 | 段數 | 判成 clap | 判成 knock | 判成 reject |
|---|---|---|---|---|
| clap | 713 | 707 | 0 | 6 |
| knock | 552 | 141 | 322 | 89 |
| reject（6 種） | 810 | **784** | 0 | 26 |

六種 reject 都有 90% 以上被當成 clap（mouse 229 段全部、bump 62 段錯 60 段）。

## 觀察

1. **99.8% 只代表 clap vs knock。** reject 錄音的 `person` 是 `team`，留一人驗證時一律放在訓練集，所以 reject 一段都沒測到。和 12-14 一樣，clap 和 knock 本來就容易分（當時 1128 段只錯 2 段）；這次的新進展是**換人也分得開**，五個人輪流當測試集，只有 p2 錯 3 段。
2. **模型實際上學成「不像 knock 就是 clap」。** reject 訓練資料只有 23 段（佔 1.4%），補充檢查 A、B 都顯示雜音大多被判成 clap。demo 時拍桌、咳嗽、說話只要觸發了 onset，就很可能變成一次拍手。
3. **GM303 在 50% 增益下，大部分 reject 聲音根本不會觸發 onset。** 8 分鐘的 reject 錄音只切出 23 段；GM303 的背景雜訊約 -52 到 -57 dBFS（Seiren 約 -76 到 -80 dBFS），偵測門檻是背景雜訊 +20 dB，而 reject 錄音的能量第 99 百分位只有 -31 到 -44 dBFS。好處是輕的雜音不會進到分類器；壞處是能觸發 onset 的雜音（碰桌、近距離咳嗽）在訓練資料裡幾乎沒有。`mixed` 沒有分種類，所以也不知道是哪些聲音觸發了 onset。
4. **50% 增益時拍手會削波。** p1、p4、p5 的 clap 錄音分別有 21、15、5 個樣本削波（13 段打擊的峰值到 0 dBFS），不符合 recording.md「最大聲拍手 -6 到 -1 dBFS、不削波」的要求。p2 的 knock 最輕（中位數 -22.5 dBFS），調低增益前要確認輕敲擊還能觸發 onset。
5. **麥克風和 SOP 不一致。** 今天用的是 GM303，不是 Seiren。兩支麥克風的背景雜訊差約 25 dB，音色也不同（補充檢查 B 中 knock 只對 58%），**兩邊的資料不能混在一起訓練**，所以這次沒有放入筆電的資料。
6. **錄音份量比 SOP 少。** SOP 要每人錄 6 種 reject，以及全組 2 段 `music`（喇叭播放遊戲音樂、整段不打擊）；今天只有 8 段不分類的 `mixed`，也沒有 `music`。

## 下一步

- **全組先決定 demo 用哪一支麥克風**（GM303 或 Seiren），再更新 DESIGN 和 recording.md。後面的錄音都用那一支，換麥克風就要重錄。
- 調低增益直到拍手不削波（例如 40%），用 `tools/record.py check` 確認；同時確認 p2 那種輕敲擊還會觸發 onset。增益寫進 `--note`。
- **補 Pi 上的 reject，照 SOP 分種類錄**，優先錄會觸發 onset 的：`bump`（碰桌、放東西、手肘）、近距離 `cough`、`laugh`，以及喇叭播遊戲音樂的 `music` 2 段。錄完先看 `segment.py` 每段切出幾段，切不出片段的種類就不用再多錄。
- 想辦法讓 reject 也能被評估：每人錄自己的 reject（`person` 用 p1–p5，而不是 `team`），留一人驗證時才會被測到。
- 每人補一段**輕拍手**和一段**重敲擊**（12-14 的待辦，今天還沒做）。
- 在 Pi 上用 `tools/live.py` 實測：模型能不能載入、單一打擊的特徵和推論耗時、onset 到分類結果的延遲。模型是用 scikit-learn 1.10.0（Python 3.14）訓練的，**Pi 上要裝同一版**；1.10 需要 Python ≥ 3.12，如果 Pi 是 3.11，要和 A 一起選兩邊都能裝的版本，鎖進 `requirements.txt` 後重新訓練。
