"""
Integration Tests for TLS TCP Control Server and Client
Verifies TLS handshake, certificate validation, message framing, ping-pong,
multi-client concurrency, and broadcast delivery.
"""

import asyncio
import ssl
import pytest
from server.control.tcp_server import AsyncTCPServer, ClientSession
from client_agent.control.tcp_client import AsyncTCPClient
from shared.messages import create_message


@pytest.mark.asyncio
async def test_tls_tcp_connection_and_ping_pong():
    """
    Starts an AsyncTCPServer on an ephemeral port, connects an AsyncTCPClient
    over TLS, performs TLS handshake, and executes a PING/PONG RTT test.
    """
    server = AsyncTCPServer(host="127.0.0.1", port=0)
    await server.start()
    assigned_port = server._server.sockets[0].getsockname()[1]

    client = AsyncTCPClient(
        server_host="127.0.0.1",
        server_port=assigned_port,
        ca_cert_path="certificates/ca.crt",
        check_hostname=False,  # testing with 127.0.0.1
    )

    try:
        await client.connect()
        assert client.is_connected

        # Send PING and measure RTT
        rtt = await client.ping()
        assert rtt >= 0.0
        assert rtt < 1000.0  # Localhost RTT must be well under 1 second
    finally:
        await client.disconnect()
        await server.stop()


@pytest.mark.asyncio
async def test_tls_rejection_without_ca():
    """
    Verifies that a client connecting without the trusted CA certificate
    fails the TLS handshake (preventing MitM attacks).
    """
    server = AsyncTCPServer(host="127.0.0.1", port=0)
    await server.start()
    assigned_port = server._server.sockets[0].getsockname()[1]

    # Client using default system CA store (which does NOT trust our dev CA)
    untrusted_ctx = ssl.create_default_context()
    untrusted_ctx.check_hostname = False

    client = AsyncTCPClient(
        server_host="127.0.0.1",
        server_port=assigned_port,
        ssl_context=untrusted_ctx,
    )

    with pytest.raises(ssl.SSLError):
        await client.connect()

    await server.stop()


@pytest.mark.asyncio
async def test_multi_client_concurrency_and_broadcast():
    """
    Verifies that the server handles 4 simultaneous client connections
    and can broadcast messages to room participants.
    """
    server = AsyncTCPServer(host="127.0.0.1", port=0)

    # Register custom room broadcast test handler
    async def handle_room_join(session: ClientSession, msg: dict):
        session.room_id = msg["payload"]["room_id"]
        session.user_id = msg["sender_id"]
        # Acknowledge
        resp = create_message(
            message_type="JOIN_RESP",
            sender_id="server",
            room_id=session.room_id,
            payload={"status": "OK"},
            message_id=msg["message_id"],
        )
        await session.send_message(resp)

    server.register_handler("JOIN", handle_room_join)
    await server.start()
    assigned_port = server._server.sockets[0].getsockname()[1]

    clients = []
    received_broadcasts = {i: [] for i in range(4)}

    try:
        # Connect 4 concurrent clients
        for i in range(4):
            c = AsyncTCPClient(
                server_host="127.0.0.1",
                server_port=assigned_port,
                ca_cert_path="certificates/ca.crt",
                check_hostname=False,
            )

            # Define per-client broadcast handler
            idx = i
            async def make_listener(c_idx):
                async def listener(msg):
                    received_broadcasts[c_idx].append(msg)
                return listener

            c.set_message_handler(await make_listener(idx))
            await c.connect()
            clients.append(c)

            # Each client joins the same room
            join_msg = create_message(
                message_type="JOIN",
                sender_id=f"user_{i}",
                payload={"room_id": "test_room_1"},
            )
            resp = await c.send_and_wait(join_msg)
            assert resp["payload"]["status"] == "OK"

        assert len(server.sessions) == 4

        # Server broadcasts an announcement to 'test_room_1', excluding client 0
        announcement = create_message(
            message_type="ROOM_ANNOUNCEMENT",
            sender_id="server",
            room_id="test_room_1",
            payload={"text": "Welcome all participants!"},
        )
        # Exclude client 0's session
        client_0_session_id = list(server.sessions.keys())[0]
        await server.broadcast_to_room("test_room_1", announcement, exclude_session_id=client_0_session_id)

        # Allow event loop a moment to deliver frames
        await asyncio.sleep(0.1)

        # Client 0 should NOT have received it; clients 1, 2, 3 SHOULD have received it
        total_delivered = sum(len(received_broadcasts[i]) for i in range(4))
        assert total_delivered == 3
        assert len(received_broadcasts[0]) == 0
        assert len(received_broadcasts[1]) == 1
        assert len(received_broadcasts[2]) == 1
        assert len(received_broadcasts[3]) == 1

    finally:
        for c in clients:
            await c.disconnect()
        await server.stop()
