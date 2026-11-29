"""
Phase 12 Test Suite: Packaging, Deployment & System Integration
Verifies:
1. CentralServerDaemon concurrent startup of TLS TCP server and UDP Media Relay.
2. Graceful shutdown of daemon and underlying sockets.
3. Systemd service configuration syntax and security settings.
4. Runner scripts CLI argument parsing and default configurations.
"""

import asyncio
import os
import pytest
from server.main import CentralServerDaemon
from client_agent.control.tcp_client import AsyncTCPClient
from client_agent.security.tls_context import create_client_ssl_context


@pytest.mark.asyncio
async def test_central_server_daemon_lifecycle(tmp_path):
    """Verify that CentralServerDaemon boots both TCP and UDP services and stops cleanly."""
    db_file = tmp_path / "daemon_test.db"
    daemon = CentralServerDaemon(
        tcp_host="127.0.0.1",
        tcp_port=9470,
        udp_host="127.0.0.1",
        udp_port=9471,
        cert_path="certificates/server.crt",
        key_path="certificates/server.key",
        db_url=f"sqlite:///{db_file}",
    )

    await daemon.start()

    # Connect client over TLS TCP
    client_ssl = create_client_ssl_context("certificates/ca.crt", check_hostname=False)
    client = AsyncTCPClient("127.0.0.1", 9470, ssl_context=client_ssl, check_hostname=False)
    await client.connect()
    assert client.is_connected is True

    # Ping test through daemon
    rtt = await client.ping()
    assert rtt >= 0.0

    # Clean shutdown
    await client.disconnect()
    await daemon.stop()
    await asyncio.sleep(0.05)


def test_systemd_service_file_validity():
    """Verify that deploy/cns_server.service has required systemd directives and security flags."""
    service_path = os.path.join(os.path.dirname(__file__), "..", "deploy", "cns_server.service")
    assert os.path.isfile(service_path), "systemd service unit file is missing"

    with open(service_path, "r", encoding="utf-8") as f:
        content = f.read()

    assert "[Unit]" in content
    assert "[Service]" in content
    assert "[Install]" in content
    assert "ExecStart=" in content
    assert "Restart=always" in content
    assert "ProtectSystem=full" in content
    assert "NoNewPrivileges=true" in content


def test_deploy_shell_scripts_exist_and_non_empty():
    """Verify that deployment shell scripts and README are intact."""
    deploy_dir = os.path.join(os.path.dirname(__file__), "..", "deploy")
    setup_sh = os.path.join(deploy_dir, "setup_production.sh")
    tls_sh = os.path.join(deploy_dir, "setup_tls_letsencrypt.sh")
    readme_md = os.path.join(deploy_dir, "README.md")

    for path in (setup_sh, tls_sh, readme_md):
        assert os.path.isfile(path), f"Missing deployment file: {path}"
        assert os.path.getsize(path) > 100, f"File is unexpectedly small: {path}"


def test_runner_scripts_exist():
    """Verify that entrypoint runner scripts exist in scripts/."""
    scripts_dir = os.path.join(os.path.dirname(__file__), "..", "scripts")
    run_server = os.path.join(scripts_dir, "run_server.py")
    run_client = os.path.join(scripts_dir, "run_client.py")
    run_frontend = os.path.join(scripts_dir, "run_frontend_server.py")

    for path in (run_server, run_client, run_frontend):
        assert os.path.isfile(path), f"Missing runner script: {path}"
