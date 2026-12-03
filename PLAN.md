# LSA 期末專題規劃：基於 Raspberry Pi 3B 的離線熱點多人搶答系統

## 背景與限制
- **課程**：Linux 系統管理實務（LSA），期末需繳交 GitHub Repo（附完整 README）並轉移至 `NCNU-OpenSource`。
- **硬體**：Raspberry Pi 3 Model B（1GB RAM，安裝 Raspberry Pi OS Lite）。
- **時間與人力**：3 週，以「**1 人可獨立完成核心**」為設計原則（題庫、簡報、測試文件可分配給隊友）。
- **開發流程**：在 Windows 電腦寫程式並本地測試 → `git push` 到 GitHub → 透過 SSH 在 Pi 上 `git pull` 執行。

## 系統核心設計（進可攻、退可守）
1. **遊戲本體（`quiz-game.service`）**：
   - Python（Flask）+ SQLite，支援題庫（JSON）、回合狀態機、防重複計分（冪等性）、斷線/重啟後保留分數進度。
   - **大螢幕主持人頁**：顯示加入用 QR Code、玩家大廳、題目與選項、倒數計時、即時作答狀態、正解解析與排行榜。
   - **手機玩家頁**：免註冊，輸入暱稱加入，透過四色大按鈕搶答（答對且越快分數越高）。
   - **預留語音外掛介面**：統一透過 `POST /api/answer`（含 `session_id`, `round_id`, `player_id`, `choice`, `source`）接收答案。若第 3 週有空，可無痛外掛 `quiz-voice.service`（USB 麥克風 + 離線 Vosk）直接打同一個 API，不需修改遊戲本體。

2. **LSA 系統管理亮點（Demo 核心）**：
   - **獨立 Wi-Fi 熱點**：使用 `hostapd` + `dnsmasq`，Pi 開機自動發射 Wi-Fi（如 `LSA-Quiz-Arena`），不依賴教室網路。
   - **網路與安全**：Nginx 反向代理（80 port）+ `ufw` 防火牆規則。
   - **systemd 服務管理**：開機自啟、低權限專屬帳號、`Restart=on-failure`、`MemoryMax=300M`、`systemd.timer` 定時備份 SQLite。
   - **故障復原 Demo**：`kill -9` 終止遊戲服務 → 網頁提示離線 → systemd 自動重啟 → 分數不遺失並用 `journalctl` 追查日誌。
   - **自動化部署**：提供 `deploy/install.sh` 一鍵安裝腳本方便重現環境。

## 下一步動作
請先檢視目前資料夾結構，並建立**第一版可在電腦本地端執行與試玩的「大螢幕＋手機搶答」網頁原型**（在瀏覽器開兩個分頁模擬主持人與玩家即可）。
