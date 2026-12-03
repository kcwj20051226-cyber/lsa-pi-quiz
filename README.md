# LSA-Pi-Quiz：基於 Raspberry Pi 的離線熱點多人知識搶答系統

> 本專案為 Linux 系統管理實務（LSA）期末專題，開發中。

## 專案結構

- `app/`：Flask 後端主程式、`templates/`（主持人頁與玩家頁）與 `static/`（CSS/JS）
- `data/`：題庫 JSON 與執行時生成的 SQLite 資料庫
- `deploy/`：樹莓派部署設定檔（`systemd/`、`nginx/`、`hotspot/` 與一鍵安裝腳本）
- `docs/`：專題規劃書、架構圖與測試報告
- `PLAN.md`：開發計畫與實作進度說明
