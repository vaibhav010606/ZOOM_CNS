#!/usr/bin/env bash
# ==============================================================================
# CNS Production TLS Setup with Let's Encrypt / Certbot
# ==============================================================================
set -euo pipefail

if [ "$#" -ne 2 ]; then
    echo "Usage: $0 <DOMAIN_NAME> <CONTACT_EMAIL>"
    echo "Example: $0 conference.example.com admin@example.com"
    exit 1
fi

DOMAIN="$1"
EMAIL="$2"

echo "[*] Installing Certbot..."
sudo apt-get update
sudo apt-get install -y certbot

echo "[*] Requesting Standalone TLS Certificate for ${DOMAIN}..."
# Ensure port 80 is open for Let's Encrypt challenge
sudo ufw allow 80/tcp comment 'Certbot Verification'

sudo certbot certonly --standalone \
    --preferred-challenges http \
    -d "${DOMAIN}" \
    --email "${EMAIL}" \
    --agree-tos \
    --non-interactive

# Copy certificates to project certificates directory or symlink
CERT_DIR="/opt/cns_aat/certificates"
sudo mkdir -p "${CERT_DIR}"
sudo cp "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" "${CERT_DIR}/server.crt"
sudo cp "/etc/letsencrypt/live/${DOMAIN}/privkey.pem" "${CERT_DIR}/server.key"
sudo chown -R cns:cns "${CERT_DIR}"
sudo chmod 600 "${CERT_DIR}/server.key"
sudo chmod 644 "${CERT_DIR}/server.crt"

echo "[+] Successfully configured Let's Encrypt TLS certificates!"
echo "Restart CNS server with: sudo systemctl restart cns_server"
