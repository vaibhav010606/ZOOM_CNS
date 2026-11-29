# Production Deployment & Operations Guide

This guide details end-to-end instructions for deploying the **Central Conferencing Server** to a cloud Linux Virtual Private Server (VPS) and running the **Local Client Media Agent** and **Web Interface** on client machines (Windows & macOS).

---

## 1. Network Topology & Port Requirements

| Protocol | Port | Direction | Function | Endpoint |
|---|---|---|---|---|
| **TCP (TLS 1.2/1.3)** | `8443` | Inbound to Server | Control, Auth, Room, Signaling | Public VPS IP |
| **UDP (AEAD Relay)** | `9000` | Inbound/Outbound | Opaque Encrypted Media Routing | Public VPS IP |
| **TCP (WebSocket)** | `8765` | Local Loopback (`127.0.0.1`) | Agent to Browser Bridge | Client Localhost |
| **TCP (HTTP/HTTPS)** | `8080` | Local or Static Host | Vanilla Web GUI Delivery | Client Localhost |

> [!IMPORTANT]
> The UDP Media Relay (`9000`) and TLS Control Server (`8443`) **must have public ports accessible on the server**.
> No client-to-client direct P2P connections are required: NAT traversal works seamlessly through the public UDP relay.

---

## 2. Server Deployment (Ubuntu / Debian VPS)

### Automated Setup
1. Clone the repository to the VPS:
   ```bash
   git clone <REPO_URL> /opt/cns_aat
   cd /opt/cns_aat
   ```
2. Run the production setup script:
   ```bash
   chmod +x deploy/*.sh
   ./deploy/setup_production.sh
   ```

### Manual Verification
- Check service status:
  ```bash
  sudo systemctl status cns_server
  ```
- Tail real-time service logs:
  ```bash
  sudo journalctl -u cns_server -f
  ```

---

## 3. Production TLS (Let's Encrypt vs. Self-Signed)

### Option A: Let's Encrypt (Public Domain)
If running on a public domain (`call.example.com`):
```bash
./deploy/setup_tls_letsencrypt.sh call.example.com admin@example.com
```

### Option B: Self-Signed Development CA
For private server IPs or testing:
1. Generate certificates on the server:
   ```bash
   python scripts/generate_dev_certificates.py
   ```
2. Distribute `certificates/ca.crt` to client machines so their agents can verify server authenticity.

---

## 4. Client Launch Instructions

### Prerequisites
- Python 3.10+ installed.
- Modern web browser (Chrome, Firefox, Safari, Edge).
- Web camera and microphone (or synthetic test mode).

### Step 1: Start the Local Media Agent
On client machines (Windows / macOS):
```bash
# If using a remote server, replace 127.0.0.1 with your server's public IP
python scripts/run_client.py --tcp-host <SERVER_IP> --tcp-port 8443 --udp-host <SERVER_IP> --udp-port 9000 --ca-cert certificates/ca.crt
```
The agent starts the localhost WebSocket bridge on `ws://127.0.0.1:8765` and prints the ephemeral auth token.

### Step 2: Start the Web Frontend
In a separate terminal:
```bash
python scripts/run_frontend_server.py --port 8080
```
Open your browser to:
```
http://127.0.0.1:8080
```
Enter the printed token (or connect automatically) and begin conferencing!
