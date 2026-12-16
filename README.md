# Pi-opoly（樹莓派知識大富翁）

> 基於 Raspberry Pi 3 Model B 與 Linux 系統管理打造的**插電即用、純離線多人互動搶答與大富翁競技場**（NCNU Linux 系統管理實務期末專題）。

![Raspberry Pi 3B 純離線實機運作照（僅接 5V 電源與 3.5mm 喇叭）](docs/images/01_hardware_setup.jpg)

---

## Concept Development

### 背景與痛點
在課堂複習、社團迎新或工作坊活動中，常見的雲端互動搶答平台（如 Kahoot）雖然操作直覺，但在實務上經常面臨以下限制：
- **高度依賴外網與穩定 Wi-Fi**：一旦教室網路不穩、無外網環境或人數過多，即無法順利進行。
- **帳號與人數門檻**：免費版常受限於參與人數上限或需註冊登入。
- **單一搶答易產生挫折感**：傳統計分搶答只要前半段分數被拉開，落後者便容易提早失去參與感。

### 核心構想
本專題以單台 **Raspberry Pi 3 Model B** 打造一套「**插電即用、純離線運作**」的區域網路互動競技場。樹莓派開機後自動建立獨立 Wi-Fi 熱點 **`LSA-Quiz-Arena`**，主持人筆電與現場玩家手機連上熱點並掃描大螢幕 QR Code，即可免安裝 App、免註冊帳號、零外網依賴直接加入對戰。

### 雙遊戲模式設計
共用同一套大廳掃碼流程與 SQLite 題庫，主持人可於開局前自由切換兩種模式：
1. **⚡ 經典搶答模式（Classic Quiz）**：
   - 限時作答與速度加分制（答對基礎 100 分＋依剩餘時間最高加 50 分）。
   - 支援連勝 Combo 視覺特效與「作答時僅播中性鎖定音 `lock.wav`、揭曉時才播對錯音效」的防劇透機制。
2. **🎲 衝刺大富翁模式（Rush Monopoly / Race to the Finish）**：
   - 結合 Linux 知識測驗與 20 張充滿資訊系／Linux 梗的命運／機會卡，並搭配 **3.5mm 實體喇叭離線中文語音播報（`espeak-ng`）**。
   - 透過交換位置、全場降速、再骰一次等事件卡增加逆轉與節目效果，讓現場 Demo 與課堂複習更具互動性與趣味性。

#### 實機畫面展示

![主持人端衝刺大富翁大螢幕畫面](docs/images/02_host_monopoly.jpg)

<p align="center">
  <img src="docs/images/03_player_mobile.jpg" width="320" alt="玩家手機端離線連線與抽取機會卡畫面">
</p>

---

## Implementation Resources

### 硬體資源
| 設備 | 規格與用途說明 |
|---|---|
| **Raspberry Pi 3 Model B** | 核心伺服器（`aarch64`、1GB RAM），同時負責 Wi-Fi AP、Web 服務與語音輸出 |
| **microSD 記憶卡** | 儲存作業系統、應用程式碼、SQLite 資料庫與本地定時備份檔 |
| **5V 電源供應器 / 行動電源** | 提供樹莓派穩定供電，實現插電即用 |
| **3.5mm 有線喇叭 / 耳機** | 連接至 Pi 3B 實體 3.5mm 類比音訊孔，輸出答題音效與即時中文語音播報 |
| **USB-to-TTL 序列埠線** | 開發與熱點除錯階段透過 `COM6` / PuTTY 登入 console；正式運作純離線無需連接 |
| **筆電與玩家手機** | 筆電投影主持人控制台（`/host`），玩家手機免安裝直接以瀏覽器加入（`/play`） |

### 軟體與系統環境
| 層級 | 採用技術 |
|---|---|
| **作業系統** | Raspberry Pi OS 64-bit（Debian / Linux `6.18.50+rpt-rpi-v8`） |
| **後端與資料庫** | Python 3、Flask、Gunicorn（2 Workers × 2 Threads）、SQLite（WAL 模式持久化狀態與題庫） |
| **前端介面** | 原生 HTML5 / CSS3 / Vanilla JavaScript（**零外部 CDN 依賴**，確保純離線 100% 載入） |
| **系統服務與網路** | Nginx（Port 80 反向代理）、`hostapd` + `dnsmasq`（獨立 Wi-Fi AP / DHCP / DNS）、`systemd`、`ufw` 防火牆 |
| **離線音訊與語音** | `espeak-ng`（中文語音合成 `-v cmn`）透過 Pipe 串接 `aplay`（ALSA `plughw:Headphones,0`） |

---

## Existing Library/Software

### Python 套件（對應 [`requirements.txt`](requirements.txt)）
| 套件名稱 | 版本需求 | 用途說明 |
|---|---|---|
| `flask` | `>=3.0.0` | 輕量級 Web 框架，提供主持人／玩家頁面與 RESTful API |
| `gunicorn` | `>=21.2.0` | 正式環境 WSGI Server，以多 Worker 穩定處理多人並發請求 |
| `qrcode[pil]` | `>=7.4.2` | 動態生成離線入場 QR Code 圖片（`/api/qr.png`） |

### Linux 系統套件（對應 [`deploy/install.sh`](deploy/install.sh) 與 [`deploy/setup_hotspot.sh`](deploy/setup_hotspot.sh)）
| 套件名稱 | 用途說明 |
|---|---|
| `python3-venv`, `python3-pip` | 建立獨立 Python 虛擬環境（`/opt/lsa-pi-quiz/.venv`）並安裝相依套件 |
| `nginx` | 監聽 Port 80，提供靜態資源服務並反向代理動態請求至本機 `127.0.0.1:5000` |
| `hostapd` | 將 `wlan0` 轉為獨立 2.4GHz Wi-Fi 存取點（SSID: `LSA-Quiz-Arena`） |
| `dnsmasq` | 提供離線區域網路 DHCP IP 派發（`192.168.4.10 ~ 192.168.4.100`）與本機 DNS 解析 |
| `ufw` | 系統防火牆，實作預設拒絕入站並僅放行必要服務連接埠 |
| `sqlite3` | 供 `deploy/backup_db.sh` 執行線上安全熱備份（`.backup`） |
| `rsync` | 於 `deploy/install.sh` 同步程式碼至 `/opt/lsa-pi-quiz` 並保留現有資料庫 |
| `alsa-utils` | 提供 `aplay`、`amixer`、`alsactl`，負責 3.5mm 類比音訊路由與音量持久化 |
| `espeak-ng` | 超輕量純離線語音合成引擎（TTS），支援中文播報比賽事件與領先超車 |

---

## Implementation Process

### 1. 系統架構與專案目錄

```mermaid
flowchart TD
    Host["主持人筆電 (/host)"] -->|Wi-Fi 192.168.4.x| AP["Wi-Fi AP: hostapd + dnsmasq (192.168.4.1)"]
    Players["玩家手機 2~15 人 (/play)"] -->|Wi-Fi 192.168.4.x| AP
    AP --> UFW["ufw 防火牆 (僅放行 22 / 53 / 67 / 80)"]
    UFW --> Nginx["Nginx 反向代理 (Port 80)"]
    Nginx -->|"/static/*"| Static["靜態資源 (host.js / player.js / style.css)"]
    Nginx -->|"proxy_pass 127.0.0.1:5000"| Gunicorn["quiz-game.service (Gunicorn + Flask)"]
    Gunicorn --> SQLite["SQLite WAL (data/quiz.db)"]
    Gunicorn --> AudioQ["AudioQueueWorker (背景執行緒佇列)"]
    AudioQ -->|"espeak-ng --stdout | aplay"| Speaker["3.5mm 實體喇叭 (plughw:Headphones,0)"]
    Timer["quiz-backup.timer (每 15 分鐘)"] --> Backup["quiz-backup.service -> /var/backups/lsa-quiz/"]
    Backup -.->|".backup"| SQLite
```

關鍵專案檔案結構：
- `app/app.py`：Flask 主程式、REST API（搶答、大富翁、題庫後台、音訊控制）與 HTML 防快取標頭。
- `app/db.py`：SQLite 資料表初始化、WAL 設定、預設題庫載入與 `--reset-questions` CLI 工具。
- `app/race.py`：衝刺大富翁狀態機、地圖生成、20 張卡片效果引擎、連鎖上限與即時播報觸發。
- `app/audio.py` / `app/generate_sounds.py`：背景非同步音效／語音佇列與本地 `.wav` 生成器（`app/sounds/*.wav`）。
- `app/templates/` 與 `app/static/`：`host.html`、`player.html`、`questions.html` 及對應純離線 JS/CSS。
- `data/questions.json` / `data/cards.json`：共用 50 題預設題庫與 20 張命運／機會卡設定檔。
- `deploy/`：`install.sh`、`setup_hotspot.sh`、`setup_audio.sh`、`backup_db.sh`、Nginx 與 `systemd` 設定檔。

### 2. 雙模式狀態機與衝刺大富翁機制演進（v5b.6）
因 Gunicorn 以多 Worker（`--workers 2`）運作，系統將**所有對戰進度、玩家座標、抽卡狀態與連鎖次數完整寫入 SQLite**（`sessions`、`players`、`answers`、`race_state`、`race_players`、`questions`、`settings`），徹底避免多行程記憶體不同步：
- **雙賽道與 3 : 3 : 4 格子配置**：
  - 支援 **30 格（預設標準版）** 與 **15 格（上台 Demo 快速版）**。
  - 中間非起終點格子依 **❓ 問題 : ⚡ 命運 : ⬜ 空白 = 3 : 3 : 4** 均勻交錯分布（30 格為 9 問題 / 9 命運 / 11 空白；15 格為 4 問題 / 4 命運 / 6 空白）。
- **問題格與 20 張命運／機會卡（[`data/cards.json`](data/cards.json)）**：
  - 踩到問題格時，**答對安全過關（無額外前進獎勵）**，**答錯或超時則進入抽取「🍀 機會卡」**懲罰輪盤；踩到命運格則抽取「⚡ 命運卡」。
  - 卡片獨立抽離至 `data/cards.json`（10 張命運卡＋10 張機會卡），支援 11 種效果（`move`、`stay`、`skip_next`、`extra_turn`、`swap_leader`、`swap_last`、`swap_random`、`leader_back`、`others_back`、`all_forward`、`all_back`）。
- **三段式互動抽卡流程**：
  1. `waiting_draw_card`：嚴格限制**僅當事玩家手機**顯示並可點擊抽卡按鈕（後端驗證非當事玩家回傳 `403` 防誤觸），Host 畫面僅提示等待並保留緊急「⏭️ 強制跳過回合」防呆按鈕。
  2. `card_reveal`：玩家呼叫 `POST /api/race/draw-card` 後，全場同步播放翻牌動畫並展示卡片名稱與效果說明，**此時尚未執行位移**。
  3. **Host 確認執行**：僅 Host 端按下「✅ 確認並執行效果」（`POST /api/race/confirm-card`）後，後端才套用卡片效果並讓棋子逐格移動。
- **單回合連鎖上限（1 次）**：卡片位移至新格子時會依序連鎖觸發新格效果，並透過 SQLite `chain_count` 限制單回合**最多連鎖 1 次**，兼顧驚喜感與現場 Demo 節奏、杜絕無限迴圈。
- **防暴雷與動畫同步（`moving` 階段）**：
  - 擲骰或確認卡片後先進入 `moving` 過渡狀態，玩家手機顯示「角色移動中…」並**鎖定顯示移動前格數（`from_pos`）與名次**防止提前暴雷。
  - 待 Host 大螢幕完整播完約 1 秒轉骰與每格 330ms 逐格跳動動畫後，主動呼叫 `POST /api/race/move-done` 才揭曉題目並從此刻開始倒數 20 秒（後端另內建 **7 秒自動超時保險**，避免 Host 分頁休眠導致卡局）。
- **徹底防瀏覽器快取**：在 `app/app.py` 透過 `@app.after_request` 對所有 HTML 頁面加上 `Cache-Control: no-store, no-cache, must-revalidate, max-age=0`，靜態資源則搭配版本號 `ASSET_VERSION = "5b.6"`（`?v=5b.6`）。

### 3. 共用 50 題庫設計
- 題目取材自《Linux 基本指令（查詢書）》，儲存於 [`data/questions.json`](data/questions.json)，依難度與教學情境整理為兩大章節分類：
  - **`Linux基本指令`**（30 題，`linux_001`～`linux_030`）：涵蓋系統查詢、檔案目錄、文字處理、權限管理、系統監控、封裝網路與 Shell 符號的實務進階情境。
  - **`Linux基本指令（簡單版）`**（20 題，`linux_easy_001`～`linux_easy_020`）：基礎指令名稱與功能對應，適合暖身或初學者快速同樂。
- 系統提供 `/host/questions` 網頁題庫管理後台（支援 CRUD、UTF-8 BOM Excel CSV 範例下載與追加／覆蓋匯入），並提供 CLI 一鍵重設工具：`python -m app.db --reset-questions`。

![題庫管理中心網頁後台與 CSV 批次匯入畫面](docs/images/05_question_admin.png)

### 4. 離線音訊架構與實戰避坑紀錄
- **非同步佇列與防劇透設計**：[`app/audio.py`](app/audio.py) 實作單一執行緒安全的 `AudioQueueWorker`，統一排程 `.wav` 音效與 `espeak-ng` 語音（語音佇列積壓超過 3 筆時自動丟棄最舊訊息防延遲），絕不阻塞 HTTP 回應；經典搶答作答當下僅播中性 `lock.wav`，揭曉時才統一依全場結果播 `correct.wav` 或 `wrong.wav`。
- **3.5mm 硬體音訊排錯**：Pi 3B 的 `card 0` 為 HDMI（未接螢幕會報錯），3.5mm 耳機孔為獨立的 `Headphones` 音效卡（`plughw:Headphones,0`）。實機排錯時透過將 `quizapp` 加入 `audio` 群組、將 `espeak-ng --stdout` 透過 Pipe 導向 `aplay -D plughw:Headphones,0 -q`，並執行 `amixer -c Headphones sset PCM 95% unmute && sudo alsactl store` 徹底解除預設靜音並持久化設定。
- **Pi 3B 無線熱點 SSH 斷線排錯**：在 Pi 3B（Broadcom `brcmfmac`）開啟 AP 模式時，預設 DSCP 標記會導致無線 SSH 封包遭丟棄；於 [`deploy/setup_hotspot.sh`](deploy/setup_hotspot.sh) 寫入 `/etc/ssh/sshd_config.d/99-lsa-qos.conf`（`IPQoS cs0 cs0`）並設定 `NetworkManager` 不接管 `wlan0`，成功根治無線 SSH 逾時問題。

### 5. 樹莓派 3B 實機壓測與容錯驗證數據
| 驗證項目 | 實測方式與環境 | 實測結果 |
|---|---|---|
| **5 人同場壓力測試** | 5 支手機＋1 台筆電同時連上 `LSA-Quiz-Arena` 遊玩雙模式 | 總記憶體 `905Mi`、已用 `392Mi`、**可用仍剩 `512Mi`**、**Swap `0B`**，輪詢與逐格動畫流暢無卡頓 |
| **系統人數上限評估** | 軟體架構（Gunicorn + SQLite）與硬體無線介面瓶頸分析 | 軟體端可負荷 **20～30 人**；實際瓶頸為 Pi 3B 內建 2.4GHz Wi-Fi AP 晶片韌體上限，純離線熱點建議 **10～15 台裝置**最穩（若外接一般 Wi-Fi 分享器可輕鬆擴充至 **30～50 人**） |
| **故障注入自動復原** | 對戰進行中於終端機執行 `sudo kill -9` 強制砍掉 Gunicorn 行程 | `systemd` 於 **2～3 秒內自動拉起服務**，網頁自動續接，SQLite 完整保留所有玩家分數與大富翁棋盤進度 |
| **斷電冷啟動驗收** | 執行 `sudo poweroff` 斷電後重新插電，全程不輸入任何指令 | **60 秒內**自動廣播 `LSA-Quiz-Arena` 熱點，可立即開局並由 3.5mm 喇叭正常發聲 |

![樹莓派 3B 實機 kill -9 自癒、free -h、ufw 與 quiz-backup.timer 驗證截圖](docs/images/04_lsa_terminal.jpg)

---

## Knowledge from Lecture

本專題完整實踐 Linux 系統管理實務（LSA）課程核心技術：

- **使用者與權限管理**：透過 `useradd --system --no-create-home --shell /usr/sbin/nologin quizapp` 建立最小權限專用系統帳號，管理 `/opt/lsa-pi-quiz` 目錄歸屬並加入 `audio` 群組。
- **Systemd 服務治理與容錯保護**：撰寫 [`deploy/systemd/quiz-game.service`](deploy/systemd/quiz-game.service)，配置 `Restart=on-failure`、`RestartSec=2`、`MemoryMax=300M`、`CPUQuota=80%`、安全沙箱（`NoNewPrivileges=true`、`ProtectSystem=strict`、`ReadWritePaths=/opt/lsa-pi-quiz/data`）及環境變數 `QUIZ_PUBLIC_URL=http://192.168.4.1`、`QUIZ_HOST_PASSWORD=lsa2026`。
- **Systemd Timer 自動化定時備份**：透過 [`deploy/systemd/quiz-backup.timer`](deploy/systemd/quiz-backup.timer)（開機 2 分鐘後首次執行、每 15 分鐘定期觸發）驅動 [`deploy/systemd/quiz-backup.service`](deploy/systemd/quiz-backup.service) 呼叫 [`deploy/backup_db.sh`](deploy/backup_db.sh)，以 `sqlite3 .backup` 安全備份至 `/var/backups/lsa-quiz/` 並自動輪替保留最新 14 份。
- **系統日誌追蹤與除錯**：運用 `journalctl -u quiz-game.service` 即時追蹤服務啟動、故障重啟事件與 API 執行紀錄。
- **離線無線熱點與反向代理**：整合 `hostapd`、`dnsmasq`（`192.168.4.1/24`）與 `quiz-ap-ip.service` 建立獨立局域網，並以 Nginx（[`deploy/nginx/lsa-quiz.conf`](deploy/nginx/lsa-quiz.conf)）將 Port 80 反向代理至僅監聽 `127.0.0.1:5000` 的 Gunicorn。
- **防火牆安全設定（UFW）**：套用 `ufw default deny incoming` 最小權限原則，僅放行 `22/tcp`（SSH）、`80/tcp`（Nginx HTTP）、`53`（DNS）與 `67/udp`（DHCP）。
- **ALSA 硬體音訊控制與持久化**：透過 `plughw:Headphones,0`、`amixer` 與 `alsactl store` 確保無桌面環境（Headless）下開機後穩定由 3.5mm 孔輸出音訊。
- **自動化部署腳本**：透過 [`deploy/install.sh`](deploy/install.sh) 與 [`deploy/setup_hotspot.sh`](deploy/setup_hotspot.sh) 實作可重複執行的環境佈建流程，確保專題可在其他 Raspberry Pi 上一鍵重現。

---

## Installation

### 1. Raspberry Pi 正式離線部署（推薦）

於已連接外網的 Raspberry Pi（Raspberry Pi OS 64-bit）依序執行：

```bash
# 1. 下載專案
git clone https://github.com/kcwj20051226-cyber/lsa-pi-quiz.git ~/lsa-pi-quiz
cd ~/lsa-pi-quiz

# 2. 執行一鍵安裝腳本（安裝套件、建立 quizapp、Nginx、systemd、ufw）
sudo bash deploy/install.sh

# 3. 同步最新 50 題預設題庫至 SQLite
cd /opt/lsa-pi-quiz
sudo -u quizapp /opt/lsa-pi-quiz/.venv/bin/python -m app.db --reset-questions

# 4. 解除 3.5mm 類比輸出靜音並永久存檔
amixer -c Headphones sset PCM 95% unmute
sudo alsactl store

# 5. 設定獨立離線 Wi-Fi 熱點（執行後 wlan0 將切換為 AP 模式 192.168.4.1）
cd ~/lsa-pi-quiz
sudo bash deploy/setup_hotspot.sh

# 6. 重啟服務並驗證題庫與音訊 API
sudo systemctl restart quiz-game.service
curl -s http://127.0.0.1/api/categories
curl -s http://127.0.0.1/api/audio/status
```

> 預期 `/api/categories` 回傳 `{"categories":{"Linux基本指令":30,"Linux基本指令（簡單版）":20},"total":50}`，且 `/api/audio/status` 顯示 `"alsa_device": "plughw:Headphones,0"`、`"aplay_available": true`、`"espeak_available": true`。

### 2. Windows / Linux 本機開發與測試

若要在一般電腦本機測試（無 `aplay` / `espeak-ng` 時會自動改以終端機輸出 `[Audio][Local]` / `[TTS][Local]` 紀錄，不影響遊玩）：

```powershell
# 1. 建立並啟用虛擬環境（Windows PowerShell）
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. 安裝相依套件（Windows 若遇原則封鎖 pip.exe，請使用 python -m pip）
python -m pip install -r requirements.txt

# 3. 啟動本機開發伺服器（預設 http://127.0.0.1:5000）
python -m app.app
```

---

## Usage

### 1. 插電即用連線流程
1. 將 Raspberry Pi 3B 接上 5V 電源與 3.5mm 喇叭，靜待約 **60 秒** 完成開機。
2. 主持人筆電與現場玩家手機連上 Wi-Fi 熱點：
   - **SSID**：`LSA-Quiz-Arena`
   - **密碼**：`lsa2026quiz`
   - *（手機若提示「此網路沒有網際網路連線」，請選擇「維持連線」）*

### 2. 各頁面入口與操作說明
| 角色 / 功能 | 網址（離線熱點） | 主要操作 |
|---|---|---|
| **主持人控制台** | `http://192.168.4.1/host` | 建立場次、選擇「經典搶答」或「衝刺大富翁（15/30 格）」與題庫分類、展示入場 QR Code、測試喇叭／靜音切換、確認卡片效果、緊急「⏭️ 強制跳過回合」 |
| **玩家手機端** | `http://192.168.4.1/play` | 掃描大螢幕 QR Code 輸入暱稱免註冊加入，依模式自動切換四色搶答按鈕或大富翁「擲骰／作答／抽卡」介面 |
| **題庫管理後台** | `http://192.168.4.1/host/questions` | 預設密碼 **`lsa2026`**；支援瀏覽、新增、編輯、刪除題目，以及下載 Excel 相容 CSV 範例檔與追加／覆蓋批次匯入 |

### 3. LSA 維運與現場故障注入驗證指令
上台 Demo 或日常維運時，可直接使用以下指令檢驗系統健康度與高可用性：

```bash
# 檢視遊戲服務與資源使用狀態
systemctl status quiz-game.service --no-pager
free -h

# 檢視防火牆規則與自動備份排程
sudo ufw status verbose
systemctl list-timers | grep quiz-backup
ls -lh /var/backups/lsa-quiz/

# 測試 3.5mm 實體喇叭離線中文語音播報
espeak-ng -v cmn -s 160 --stdout "樹莓派離線大富翁語音播報系統運作正常" | aplay -D plughw:Headphones,0 -q

# 【現場故障注入測試】強制終止 Gunicorn，驗證 2~3 秒內自動復原且進度不歸零
sudo kill -9 $(pgrep -f gunicorn | head -n 1)
journalctl -u quiz-game.service -n 20 --no-pager
```

---

## Job Assignment

<table>
  <thead>
    <tr>
      <th align="left" width="120">組員姓名</th>
      <th align="left">負責項目</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><strong>陳昱維</strong></td>
      <td>前期企劃與討論、Raspberry Pi 離線熱點與 LSA 維運部署（<code>hostapd</code> / <code>dnsmasq</code> / Nginx / UFW / <code>systemd</code> / 定時備份）、3.5mm 音訊與離線中文語音（ALSA / <code>espeak-ng</code>）、後端 API 與 SQLite 狀態機、前端主持人／玩家介面與動畫、50 題庫與 20 張卡片企劃、實機壓測與故障自癒驗收</td>
    </tr>
    <tr>
      <td><strong>陳少宇</strong></td>
      <td>前期企劃與討論、後端系統與資料庫</td>
    </tr>
    <tr>
      <td><strong>卓進幸</strong></td>
      <td>前期企劃與討論、文件整理、簡報製作與現場發表</td>
    </tr>
    <tr>
      <td><strong>陳傳盛</strong></td>
      <td>文件整理、簡報製作與現場發表</td>
    </tr>
    <tr>
      <td><strong>蔡育儒</strong></td>
      <td>無</td>
    </tr>
  </tbody>
</table>

---

## References

- **題庫參考教材**：NCNU-OpenSource《Linux 基本指令（查詢書）》— https://hackmd.io/@ncnu-opensource/B1rSAWWqze
- **Flask Official Documentation** — https://flask.palletsprojects.com/
- **Gunicorn Documentation** — https://docs.gunicorn.org/
- **SQLite Documentation (WAL Mode & Online Backup)** — https://www.sqlite.org/docs.html
- **Nginx Reverse Proxy Guide** — https://docs.nginx.com/
- **eSpeak NG Speech Synthesizer** — https://github.com/espeak-ng/espeak-ng
- **Raspberry Pi Official Documentation** — https://www.raspberrypi.com/documentation/
