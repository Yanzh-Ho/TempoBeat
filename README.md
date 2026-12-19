# TempoBeat
##專案簡介
##使用資源
##Existing Library/Software 技術概覽
# 專案名稱

## 專案簡介
- ㄚㄚㄚ
- ㄚㄚㄚ
- ㄚㄚㄚ

## 使用資源
- **硬體設備**：ㄚㄚㄚ
- **開發與遠端環境**：ㄚㄚㄚ
- **軟體與影像互動資源**：ㄚㄚㄚ

## 技術概覽
- **ㄚㄚㄚ**：ㄚㄚㄚ
- **ㄚㄚㄚ**：ㄚㄚㄚ
- **ㄚㄚㄚ**：ㄚㄚㄚ

## 執行流程
- **環境與硬體準備**：ㄚㄚㄚ
- **觸發**：ㄚㄚㄚ
- **狀態回饋與結束流程**：ㄚㄚㄚ

## 系統流程圖
- **輸入與偵測層**：ㄚㄚㄚ
- **邏輯與控制層**：ㄚㄚㄚ
- **輸出與回饋層**：ㄚㄚㄚ

## 用法
- **ㄚㄚㄚ**：
- 
## 參考文獻
- **ㄚㄚㄚ**：

## 開發文件
- 設計文件：[docs/DESIGN.md](docs/DESIGN.md)
- 給 AI agent 的規則：[AGENTS.md](AGENTS.md)
- 啟動遊戲：`python -m tempobeat`（用 `--device "Seiren"` 指定麥克風；`--keyboard` 不開麥克風）。鍵盤 F 拍手、J 敲擊隨時都能用，按 S 開關麥克風（登入畫面除外）
- 需要 `data/models/classifier.joblib`（不在 git 裡，用 `tools/segment.py` 和 `tools/train.py` 產生，或從組員那裡複製）和 `assets/music/` 的音檔
- 執行測試：`python -m pytest`

## 授權
[MIT](LICENSE)。外部素材沿用各自原本的授權，見 [assets/CREDITS.md](assets/CREDITS.md)。
