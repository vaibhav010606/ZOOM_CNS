# Secure Video/Audio Call App Using Sockets (Mini-Conferencing)

A low-level computer networks implementation of a centralized multi-party conferencing system using custom Python TCP and UDP sockets.

## Protocol Architecture
- **Control Channel:** TCP + TLS 1.3 / 1.2 with 4-byte big-endian length-prefixed framing.
- **Media Channel:** UDP Datagrams with 44-byte binary header + AES-256-GCM AEAD authenticated encryption.
- **Application-Layer Fragmentation:** Video frames split into <= 1200-byte datagrams to avoid IP fragmentation.
- **Local Bridge:** Localhost WebSocket connects vanilla HTML5/JS frontend to the client media agent.

## Directory Structure
- `server/`: Centralized TCP control broker & opaque UDP media relay.
- `client_agent/`: Local Python daemon capturing media, encrypting, and handling socket I/O.
- `frontend/`: Vanilla HTML5/CSS3/JavaScript UI (Video canvas, controls, chat).
- `shared/`: Protocol constants, binary struct definitions, and message schemas.
- `certificates/`: Development TLS certificates (Root CA & Server Cert).
- `scripts/`: Environment verification and utility scripts.
- `tests/`: Automated unit and integration test suites.

#run_command:python -u scripts\run_all.py