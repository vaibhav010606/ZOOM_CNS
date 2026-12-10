"""
Initial Environment & Shared Protocol Unit Tests
"""

import socket
import ssl
from pathlib import Path
from shared.constants import (
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
    UDP_HEADER_SIZE,
    MAX_DATAGRAM_SIZE,
    MAX_MEDIA_PAYLOAD_SIZE,
    TCP_LENGTH_PREFIX_SIZE,
    REPLAY_WINDOW_SIZE,
    MAX_ROOM_PARTICIPANTS,
)


def test_shared_constants_integrity():
    """Verify application-layer MTU math and header sizes."""
    assert UDP_MAGIC_BYTE == 0xCA
    assert PROTOCOL_VERSION == 1
    assert UDP_HEADER_SIZE == 40
    assert TCP_LENGTH_PREFIX_SIZE == 4
    assert MAX_ROOM_PARTICIPANTS == 4
    assert REPLAY_WINDOW_SIZE == 64

    # Ensure application MTU math does not cause overflow:
    # 1200 - 40 (header) - 16 (GCM tag) = 1144 bytes
    assert MAX_DATAGRAM_SIZE == 1200
    assert MAX_MEDIA_PAYLOAD_SIZE == 1144


def test_socket_creation_stream_and_dgram():
    """Verify OS permissions allow raw stream (TCP) and datagram (UDP) sockets."""
    s_tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s_tcp.bind(("127.0.0.1", 0))
    port_tcp = s_tcp.getsockname()[1]
    s_tcp.close()
    assert port_tcp > 0

    s_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s_udp.bind(("127.0.0.1", 0))
    port_udp = s_udp.getsockname()[1]
    s_udp.close()
    assert port_udp > 0


def test_generated_certificates_exist():
    """Verify that TLS certificates generated for development are present and readable."""
    cert_dir = Path("certificates")
    assert (cert_dir / "ca.crt").exists()
    assert (cert_dir / "server.crt").exists()
    assert (cert_dir / "server.key").exists()

    # Verify that the server certificate can be loaded into an SSLContext
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(
        certfile=str(cert_dir / "server.crt"),
        keyfile=str(cert_dir / "server.key"),
    )
    assert ctx is not None


def test_generated_certificates_pass_strict_x509_verification(tmp_path):
    """Verify generate_dev_certs produces certs accepted under ssl.VERIFY_X509_STRICT."""
    import threading
    from scripts.generate_dev_certificates import generate_dev_certs
    from server.security.tls_context import create_server_ssl_context
    from client_agent.security.tls_context import create_client_ssl_context

    generate_dev_certs(str(tmp_path))
    srv_ctx = create_server_ssl_context(str(tmp_path / "server.crt"), str(tmp_path / "server.key"))

    for cli_ctx in (
        create_client_ssl_context(str(tmp_path / "ca.crt"), check_hostname=True),
        ssl.create_default_context(cafile=str(tmp_path / "ca.crt")),
    ):
        if hasattr(ssl, "VERIFY_X509_STRICT"):
            cli_ctx.verify_flags |= ssl.VERIFY_X509_STRICT

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]

            def accept_once():
                conn, _ = listener.accept()
                with srv_ctx.wrap_socket(conn, server_side=True) as tls_conn:
                    assert tls_conn.recv(4) == b"ping"
                    tls_conn.sendall(b"pong")

            thread = threading.Thread(target=accept_once, daemon=True)
            thread.start()

            with socket.create_connection(("127.0.0.1", port), timeout=3) as raw_sock:
                with cli_ctx.wrap_socket(raw_sock, server_hostname="localhost") as tls_sock:
                    tls_sock.sendall(b"ping")
                    assert tls_sock.recv(4) == b"pong"
            thread.join(timeout=3)


def test_requirements_include_runtime_dependencies():
    """Verify requirements.txt declares PyJWT and other required packages."""
    req_text = Path("requirements.txt").read_text(encoding="utf-8")
    assert "PyJWT" in req_text
    assert "requests" in req_text
    assert "pytest-asyncio" in req_text
