"""
Unified Single-Command Runner
Launches all required services simultaneously in one unified process manager:
1. Central TLS Control Server (8443) & UDP Relay (9000)
2. PC Host Media Agent (ws://127.0.0.1:8765) with Physical DirectShow Webcam
3. Phone Media Agent (ws://0.0.0.0:8766) with Synthetic/Remote Video
4. Frontend HTTP Web Server (http://0.0.0.0:8080)

Press Ctrl+C to cleanly stop all services at once.
"""

import os
import sys
import time
import subprocess
import signal

PYTHON = sys.executable
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

SERVICES = [
    {
        "name": "Central Server",
        "cmd": [
            PYTHON, "-u", os.path.join(ROOT_DIR, "scripts", "run_server.py"),
            "--tcp-host", "0.0.0.0",
            "--tcp-port", "8443",
            "--udp-host", "0.0.0.0",
            "--udp-port", "9000",
        ],
    },
    {
        "name": "PC Media Agent",
        "cmd": [
            PYTHON, "-u", os.path.join(ROOT_DIR, "scripts", "run_client.py"),
            "--tcp-host", "127.0.0.1",
            "--tcp-port", "8443",
            "--udp-host", "127.0.0.1",
            "--udp-port", "9000",
            "--ws-host", "127.0.0.1",
            "--ws-port", "8765",
            "--ca-cert", os.path.join(ROOT_DIR, "certificates", "ca.crt"),
            "--token", "dev_token_123",
            "--ws-ssl",
            "--ws-cert", os.path.join(ROOT_DIR, "certificates", "server.crt"),
            "--ws-key", os.path.join(ROOT_DIR, "certificates", "server.key"),
        ],
    },
    {
        "name": "Phone Media Agent",
        "cmd": [
            PYTHON, "-u", os.path.join(ROOT_DIR, "scripts", "run_client.py"),
            "--tcp-host", "127.0.0.1",
            "--tcp-port", "8443",
            "--udp-host", "127.0.0.1",
            "--udp-port", "9000",
            "--ws-host", "0.0.0.0",
            "--ws-port", "8766",
            "--ca-cert", os.path.join(ROOT_DIR, "certificates", "ca.crt"),
            "--token", "dev_token_123",
            "--synthetic-video",
            "--ws-ssl",
            "--ws-cert", os.path.join(ROOT_DIR, "certificates", "server.crt"),
            "--ws-key", os.path.join(ROOT_DIR, "certificates", "server.key"),
        ],
    },
    {
        "name": "Frontend Web Server",
        "cmd": [
            PYTHON, "-u", os.path.join(ROOT_DIR, "scripts", "run_frontend_server.py"),
            "--host", "0.0.0.0",
            "--port", "8080",
            "--ssl",
            "--cert", os.path.join(ROOT_DIR, "certificates", "server.crt"),
            "--key", os.path.join(ROOT_DIR, "certificates", "server.key"),
        ],
    },
]


def main():
    print("=" * 65)
    print("  CNS Secure Conferencing - Unified Launcher")
    print("  Starting all 4 conferencing services...")
    print("=" * 65)

    processes = []

    try:
        # 1. Start Central Server first
        srv = SERVICES[0]
        print(f"[+] Launching {srv['name']}...")
        p_srv = subprocess.Popen(srv["cmd"], cwd=ROOT_DIR)
        processes.append((srv["name"], p_srv))
        time.sleep(1.5)  # brief pause for TCP/UDP ports to bind

        # 2. Start Agents and Web Server
        for s in SERVICES[1:]:
            print(f"[+] Launching {s['name']}...")
            p = subprocess.Popen(s["cmd"], cwd=ROOT_DIR)
            processes.append((s["name"], p))
            time.sleep(0.5)

        print("\n" + "=" * 65)
        print("  ALL SERVICES ACTIVE & READY OVER SECURE HTTPS/WSS:")
        print("  - Host (PC):   https://localhost:8080")
        print("  - Phone / LAN: https://192.168.0.164:8080/?port=8766")
        print("  Press Ctrl+C to terminate all services together.")
        print("=" * 65 + "\n")

        # Monitor loop
        while True:
            time.sleep(1.0)
            for name, proc in processes:
                poll = proc.poll()
                if poll is not None:
                    print(f"[!] Warning: {name} exited unexpectedly with code {poll}")

    except KeyboardInterrupt:
        print("\n[*] Stopping all services...")
    finally:
        for name, proc in reversed(processes):
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                print(f"[-] {name} stopped.")
        print("[*] All services terminated cleanly.")


if __name__ == "__main__":
    main()
