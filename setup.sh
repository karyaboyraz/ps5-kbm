#!/bin/bash
# PS5 KBM Emulator - Pi 5 Setup
set -e

echo "=== PS5 KBM Emulator Setup ==="

# Install dependencies
echo "[1/3] Paketler kuruluyor..."
sudo apt-get update -qq
sudo apt-get install -y -qq bluez bluez-tools python3-dbus python3-gi 2>/dev/null

# evdev already installed via pip
python3 -c "import evdev" 2>/dev/null || sudo pip3 install evdev --break-system-packages

# Allow non-root BT HID (optional, we run as root anyway)
echo "[2/3] Bluetooth izinleri ayarlaniyor..."
sudo usermod -a -G bluetooth $(whoami) 2>/dev/null || true

# Create systemd service for easy start/stop
echo "[3/3] Systemd servisi olusturuluyor..."
sudo tee /etc/systemd/system/ps5-kbm.service > /dev/null << 'UNIT'
[Unit]
Description=PS5 KBM Emulator
After=bluetooth.service

[Service]
Type=simple
ExecStart=/usr/bin/python3 /home/karyapoyraz/ps5-kbm/ds5_bt_emulator.py
WorkingDirectory=/home/karyapoyraz/ps5-kbm
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload

echo ""
echo "=== Setup Tamamlandi ==="
echo "Calistirmak icin:"
echo "  sudo python3 /home/karyapoyraz/ps5-kbm/ds5_bt_emulator.py"
echo ""
echo "Veya servis olarak:"
echo "  sudo systemctl start ps5-kbm"
echo ""
