#!/usr/bin/env bash
# Phase 3 one-click deployment script for Raspberry Pi OS Lite
# Installs Flask/Gunicorn app, systemd service + backup timer, Nginx, and ufw.
# Run as root: sudo bash deploy/install.sh

set -euo pipefail

APP_DIR="/opt/lsa-pi-quiz"
APP_USER="quizapp"
BACKUP_DIR="/var/backups/lsa-quiz"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ $EUID -ne 0 ]]; then
  echo "請使用 sudo 執行：sudo bash deploy/install.sh"
  exit 1
fi

echo "==> [1/7] 安裝系統相依套件 (python3-venv, nginx, ufw, sqlite3, alsa-utils, espeak-ng)..."
apt-get update -y
apt-get install -y python3-venv python3-pip nginx ufw sqlite3 rsync alsa-utils espeak-ng

echo "==> [2/7] 建立低權限系統帳號 (${APP_USER}) 並加入 audio 群組..."
if ! id -u "${APP_USER}" >/dev/null 2>&1; then
  useradd --system --no-create-home --shell /usr/sbin/nologin "${APP_USER}"
fi
usermod -aG audio "${APP_USER}"

echo "==> [3/7] 同步專案程式到 ${APP_DIR}..."
mkdir -p "${APP_DIR}" "${BACKUP_DIR}"
if [[ "${REPO_DIR}" != "${APP_DIR}" ]]; then
  rsync -a --delete \
    --exclude '.git' \
    --exclude '.venv' \
    --exclude 'data/*.db' \
    --exclude 'data/*.db-wal' \
    --exclude 'data/*.db-shm' \
    "${REPO_DIR}/" "${APP_DIR}/"
fi
mkdir -p "${APP_DIR}/data"
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}" "${BACKUP_DIR}"

echo "==> [4/7] 建立 Python 虛擬環境並安裝套件..."
if [[ ! -d "${APP_DIR}/.venv" ]]; then
  sudo -u "${APP_USER}" python3 -m venv "${APP_DIR}/.venv"
fi
sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m pip install --upgrade pip
sudo -u "${APP_USER}" "${APP_DIR}/.venv/bin/python" -m pip install -r "${APP_DIR}/requirements.txt"

echo "==> [5/7] 設定 3.5mm 音訊輸出並啟用 systemd 服務與定時備份..."
bash "${APP_DIR}/deploy/setup_audio.sh" || true
cp "${APP_DIR}/deploy/systemd/quiz-game.service" /etc/systemd/system/quiz-game.service
cp "${APP_DIR}/deploy/systemd/quiz-backup.service" /etc/systemd/system/quiz-backup.service
cp "${APP_DIR}/deploy/systemd/quiz-backup.timer" /etc/systemd/system/quiz-backup.timer

# If not running on AP yet, let QUIZ_PUBLIC_URL auto-detect unless AP is configured
if ! ip addr show wlan0 2>/dev/null | grep -q "192.168.4.1"; then
  sed -i '/QUIZ_PUBLIC_URL/d' /etc/systemd/system/quiz-game.service
fi

systemctl daemon-reload
systemctl enable --now quiz-game.service
systemctl enable --now quiz-backup.timer

echo "==> [6/7] 設定 Nginx 反向代理 (Port 80 -> 127.0.0.1:5000)..."
cp "${APP_DIR}/deploy/nginx/lsa-quiz.conf" /etc/nginx/sites-available/lsa-quiz.conf
ln -sf /etc/nginx/sites-available/lsa-quiz.conf /etc/nginx/sites-enabled/lsa-quiz.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "==> [7/7] 設定 ufw 防火牆 (僅放行 22/80/53/67)..."
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp comment "SSH"
ufw allow 80/tcp comment "Nginx HTTP"
ufw allow 53 comment "dnsmasq DNS"
ufw allow 67/udp comment "dnsmasq DHCP"
ufw --force enable

echo ""
echo "✅ 階段 3 部署完成！"
echo "   - 檢視服務：systemctl status quiz-game.service"
echo "   - 檢視防火牆：sudo ufw status verbose"
echo "   - 檢視備份排程：systemctl list-timers | grep quiz-backup"
