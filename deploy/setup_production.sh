#!/usr/bin/env bash
# ==============================================================================
# CNS Secure Video/Audio Conferencing: Production VPS Setup Script (Ubuntu/Debian)
# ==============================================================================
set -euo pipefail

echo "=========================================================="
echo " Starting CNS Production Central Server Setup"
echo "=========================================================="

# 1. Update OS packages and install Python 3, pip, venv, and build tools
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv ufw git curl libssl-dev libgl1 libglib2.0-0

# 2. Create system user for CNS service
if ! id -u cns >/dev/null 2>&1; then
    sudo useradd --system --shell /usr/sbin/nologin --comment "CNS Conferencing Service" cns
    echo "[+] Created service user: cns"
fi

# 3. Create deployment directory
DEPLOY_DIR="/opt/cns_aat"
sudo mkdir -p "${DEPLOY_DIR}"
sudo chown -R cns:cns "${DEPLOY_DIR}"

# 4. Copy project files (assuming run from project root)
echo "[*] Copying project files to ${DEPLOY_DIR}..."
sudo cp -r . "${DEPLOY_DIR}/"
sudo chown -R cns:cns "${DEPLOY_DIR}"

# 5. Set up Python virtual environment and dependencies
echo "[*] Setting up Python virtual environment..."
sudo -u cns python3 -m venv "${DEPLOY_DIR}/venv"
sudo -u cns "${DEPLOY_DIR}/venv/bin/pip" install --upgrade pip
sudo -u cns "${DEPLOY_DIR}/venv/bin/pip" install -r "${DEPLOY_DIR}/requirements.txt"

# 6. Configure UFW Firewall (TCP 8443 for Control, UDP 9000 for Media Relay)
echo "[*] Configuring firewall rules (UFW)..."
sudo ufw allow 22/tcp comment 'SSH'
sudo ufw allow 8443/tcp comment 'CNS TLS TCP Control Socket'
sudo ufw allow 9000/udp comment 'CNS Encrypted UDP Media Relay'
sudo ufw --force enable
sudo ufw status verbose

# 7. Install and enable systemd service
echo "[*] Installing systemd service unit..."
sudo cp "${DEPLOY_DIR}/deploy/cns_server.service" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable cns_server.service
sudo systemctl restart cns_server.service

echo "=========================================================="
echo " CNS Production Central Server successfully installed!"
echo " Check service status with: sudo systemctl status cns_server"
echo " View live logs with:       sudo journalctl -u cns_server -f"
echo "=========================================================="
