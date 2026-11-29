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
