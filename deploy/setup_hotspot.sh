#!/usr/bin/env bash
# Phase 4 Wi-Fi AP setup script (hostapd + dnsmasq on wlan0 = 192.168.4.1)
# WARNING: This switches wlan0 to AP mode! Run via Ethernet SSH or USB-TTL serial,
# or be ready to reconnect to Wi-Fi SSID "LSA-Quiz-Arena" (password: lsa2026quiz).
# Run as root: sudo bash deploy/setup_hotspot.sh

set -euo pipefail

APP_DIR="/opt/lsa-pi-quiz"

if [[ $EUID -ne 0 ]]; then
  echo "請使用 sudo 執行：sudo bash deploy/setup_hotspot.sh"
  exit 1
fi

echo "==> [1/5] 檢查並安裝 hostapd 與 dnsmasq..."
if ! command -v hostapd >/dev/null 2>&1 || ! command -v dnsmasq >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y hostapd dnsmasq
fi

echo "==> [2/5] 解除 rfkill Wi-Fi 軟鎖並設定靜態 IP 192.168.4.1/24..."
rfkill unblock wifi || true

# Support both NetworkManager (Raspberry Pi OS Bookworm) and dhcpcd (Bullseye)
if systemctl is-active --quiet NetworkManager; then
  echo "    偵測到 NetworkManager：將 wlan0 設為 unmanaged 並由 systemd 腳本指派靜態 IP..."
  mkdir -p /etc/NetworkManager/conf.d
  cat >/etc/NetworkManager/conf.d/99-lsa-ap-unmanaged.conf <<'EOF'
[keyfile]
unmanaged-devices=interface-name:wlan0
EOF
  nmcli device set wlan0 managed no 2>/dev/null || true
  systemctl restart NetworkManager || true

  cat >/etc/systemd/system/quiz-ap-ip.service <<'EOF'
[Unit]
Description=Assign static IP 192.168.4.1/24 to wlan0 for LSA-Quiz AP
Before=hostapd.service dnsmasq.service
After=sys-subsystem-net-devices-wlan0.device

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/sbin/ip link set wlan0 up
ExecStart=/sbin/ip addr replace 192.168.4.1/24 dev wlan0

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now quiz-ap-ip.service
elif [[ -f /etc/dhcpcd.conf ]]; then
  echo "    偵測到 dhcpcd：寫入 wlan0 靜態 IP 設定..."
  if ! grep -q "LSA-Quiz-Arena AP" /etc/dhcpcd.conf; then
    cat >>/etc/dhcpcd.conf <<'EOF'

# LSA-Quiz-Arena AP
interface wlan0
    static ip_address=192.168.4.1/24
    nohook wpa_supplicant
EOF
  fi
  systemctl restart dhcpcd || true
fi

echo "==> [3/5] 套用 hostapd 與 dnsmasq 設定..."
cp "${APP_DIR}/deploy/hotspot/hostapd.conf" /etc/hostapd/hostapd.conf
if [[ -f /etc/default/hostapd ]]; then
  sed -i 's|^#\?DAEMON_CONF=.*|DAEMON_CONF="/etc/hostapd/hostapd.conf"|' /etc/default/hostapd
fi

if [[ -f /etc/dnsmasq.conf && ! -f /etc/dnsmasq.conf.orig ]]; then
  mv /etc/dnsmasq.conf /etc/dnsmasq.conf.orig
fi
cp "${APP_DIR}/deploy/hotspot/dnsmasq.conf" /etc/dnsmasq.conf

echo "==> [4/5] 啟用 hostapd、dnsmasq 並優化 SSH Wi-Fi QoS..."
mkdir -p /etc/ssh/sshd_config.d
cat >/etc/ssh/sshd_config.d/99-lsa-qos.conf <<'EOF'
# Prevent Broadcom brcmfmac AP from dropping DSCP-marked SSH packets
IPQoS cs0 cs0
EOF
if sshd -t 2>/dev/null; then
  systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
fi

systemctl unmask hostapd
systemctl enable hostapd dnsmasq
systemctl restart hostapd
systemctl restart dnsmasq

echo "==> [5/5] 鎖定 QUIZ_PUBLIC_URL=http://192.168.4.1 並重啟遊戲服務..."
cp "${APP_DIR}/deploy/systemd/quiz-game.service" /etc/systemd/system/quiz-game.service
systemctl daemon-reload
systemctl restart quiz-game.service

echo ""
echo "✅ 階段 4 離線熱點設定完成！"
echo "   - Wi-Fi SSID: LSA-Quiz-Arena"
echo "   - Wi-Fi 密碼: lsa2026quiz"
echo "   - 主持人網址: http://192.168.4.1/host"
echo "   - 玩家網址  : http://192.168.4.1/play  (或 http://quiz.local/play)"
