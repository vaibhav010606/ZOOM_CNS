"""
Phase 10 Test Suite: In-Call Controls, Screen Sharing Transport & Host Administration

Tests in this file:
  1. test_room_capacity_and_join_limits     — 4 users join; 5th rejected with ROOM_FULL
  2. test_in_call_chat_broadcast           — Text chat broadcast across all connected clients
  3. test_screen_share_independent_stream   — STREAM_TYPE_SCREEN routes alongside STREAM_TYPE_VIDEO
  4. test_host_kick_permission_enforcement — Host kicks peer; non-host kick attempt rejected
  5. test_host_migration_on_leave          — Host leaves -> next oldest participant becomes host
  6. test_host_end_room_broadcast          — Host ends room -> all participants receive ROOM_ENDED
"""

import asyncio
import os
import pytest
from typing import List

from shared.constants import (
    STREAM_TYPE_VIDEO,
    STREAM_TYPE_SCREEN,
)
from shared.messages import (
    MSG_CHAT,
    MSG_PARTICIPANT_LEFT,
    MSG_ROOM_STATE,
)
from server.control.tcp_server import AsyncTCPServer
from server.control.message_handler import ControlHandler
from server.database.db import Database
from server.rooms.room_manager import RoomManager
from server.security.tls_context import create_server_ssl_context
from server.media.udp_relay import UDPRelayServer
from client_agent.control.tcp_client import AsyncTCPClient
from client_agent.control.control_handler import ClientControlHandler
from client_agent.security.tls_context import create_client_ssl_context
from client_agent.media.udp_client import AsyncUDPClient
from client_agent.security.crypto_engine import MediaCryptoEngine
from client_agent.media.video_decoder import encode_frame, decode_frame
import numpy as np


HOST = "127.0.0.1"
CA_CERT = "certificates/ca.crt"
SERVER_CERT = "certificates/server.crt"
SERVER_KEY = "certificates/server.key"


async def setup_test_environment(tcp_port: int, udp_port: int, db_path: str):
    """Spawns TLS TCP Control Server and UDP Relay Server."""
    server_ssl = create_server_ssl_context(SERVER_CERT, SERVER_KEY)
    tcp_server = AsyncTCPServer(host=HOST, port=tcp_port, ssl_context=server_ssl)
    db = Database(f"sqlite:///{db_path}")
    room_mgr = RoomManager()
    ControlHandler(tcp_server, database=db, room_manager=room_mgr, udp_relay_port=udp_port)

    await tcp_server.start()

    udp_relay = UDPRelayServer(host=HOST, port=udp_port)
    await udp_relay.start()

    return tcp_server, udp_relay, db, room_mgr


@pytest.mark.asyncio
async def test_room_capacity_and_join_limits(tmp_path):
    """Verify max 4 participants per room; 5th user receives ROOM_FULL error."""
    tcp_port = 9441
    udp_port = 9011
    db_file = tmp_path / "test_cap.db"
    tcp_server, udp_relay, db, room_mgr = await setup_test_environment(tcp_port, udp_port, str(db_file))

    clients: List[AsyncTCPClient] = []
    ctrls: List[ClientControlHandler] = []

    try:
        # Create 5 client sessions
        for i in range(5):
            cli = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
            await cli.connect()
            ctrl = ClientControlHandler(cli)
            clients.append(cli)
            ctrls.append(ctrl)
            # Register & login
            await ctrl.register(f"user_{i}", "Pass1234!")
            await ctrl.login(f"user_{i}", "Pass1234!")

        # Client 0 creates room
        create_res = await ctrls[0].create_room("Capacity Test Room")
        room_id = create_res["payload"]["room_id"]

        # Client 0 joins (participant 1)
        j0 = await ctrls[0].join_room(room_id)
        assert j0["payload"]["status"] == "OK"

        # Clients 1, 2, 3 join (participants 2, 3, 4)
        for i in [1, 2, 3]:
            res = await ctrls[i].join_room(room_id)
            assert res["payload"]["status"] == "OK"

        # Client 4 tries to join (participant 5 -> exceeds MAX_ROOM_PARTICIPANTS)
        j4 = await ctrls[4].join_room(room_id)
        assert j4["payload"]["status"] == "ERROR"
        assert j4["payload"]["reason"] == "ROOM_FULL"

    finally:
        for c in clients:
            await c.close()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_in_call_chat_broadcast(tmp_path):
    """Verify that text chat messages are broadcast to all participants in the room."""
    tcp_port = 9442
    udp_port = 9012
    db_file = tmp_path / "test_chat.db"
    tcp_server, udp_relay, db, room_mgr = await setup_test_environment(tcp_port, udp_port, str(db_file))

    clients = []
    ctrls = []
    received_chats = {0: [], 1: [], 2: []}

    try:
        for i in range(3):
            cli = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
            await cli.connect()

            # Set up notification callback
            idx = i
            async def on_msg(m, client_idx=idx):
                if m.get("message_type") == MSG_CHAT:
                    received_chats[client_idx].append(m["payload"])

            cli.set_message_handler(on_msg)
            ctrl = ClientControlHandler(cli)
            clients.append(cli)
            ctrls.append(ctrl)

            await ctrl.register(f"chat_user_{i}", "Pass1234!")
            await ctrl.login(f"chat_user_{i}", "Pass1234!")

        # User 0 creates room and all 3 join
        c_res = await ctrls[0].create_room("Chat Room")
        room_id = c_res["payload"]["room_id"]
        for ctrl in ctrls:
            await ctrl.join_room(room_id)

        # User 1 sends chat
        await ctrls[1].send_chat("Hello from User 1!")

        # Allow broadcast to arrive
        await asyncio.sleep(0.15)

        # All 3 clients should have received the chat message
        for i in range(3):
            assert len(received_chats[i]) >= 1
            chat = received_chats[i][0]
            assert chat["text"] == "Hello from User 1!"
            assert chat["username"] == "chat_user_1"

    finally:
        for c in clients:
            await c.close()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_screen_share_independent_stream():
    """
    Verify that STREAM_TYPE_SCREEN and STREAM_TYPE_VIDEO run concurrently
    over the UDP relay without fragment collision.
    """
    udp_port = 9013
    relay = UDPRelayServer(host=HOST, port=udp_port)
    await relay.start()

    room_id = 555
    alice_id = 111
    bob_id = 222
    shared_key = os.urandom(32)

    alice_crypto = MediaCryptoEngine(sender_id=alice_id, room_key=shared_key)
    bob_crypto = MediaCryptoEngine(sender_id=bob_id, room_key=shared_key)

    alice = AsyncUDPClient(HOST, udp_port, room_id=room_id, sender_id=alice_id, crypto_engine=alice_crypto)
    bob = AsyncUDPClient(HOST, udp_port, room_id=room_id, sender_id=bob_id, crypto_engine=bob_crypto)

    await alice.start()
    await bob.start()
    await alice.register_with_relay()
    await bob.register_with_relay()

    # Bob's assemblers
    video_assembler = bob.get_frame_assembler(STREAM_TYPE_VIDEO)
    screen_assembler = bob.get_frame_assembler(STREAM_TYPE_SCREEN)

    received_video = []
    received_screen = []

    bob.register_stream_listener(
        STREAM_TYPE_VIDEO,
        lambda h, p: (
            lambda res: received_video.append(res) if res else None
        )(video_assembler.add_fragment(h["sender_id"], h["frame_id"], h["fragment_index"], h["total_fragments"], p))
    )

    bob.register_stream_listener(
        STREAM_TYPE_SCREEN,
        lambda h, p: (
            lambda res: received_screen.append(res) if res else None
        )(screen_assembler.add_fragment(h["sender_id"], h["frame_id"], h["fragment_index"], h["total_fragments"], p))
    )

    try:
        # Create distinct test frames
        frame_cam = np.zeros((240, 320, 3), dtype=np.uint8)
        frame_cam[:] = (50, 100, 150)
        jpeg_cam = encode_frame(frame_cam, quality=80)

        frame_screen = np.zeros((480, 640, 3), dtype=np.uint8)
        frame_screen[:] = (200, 200, 200)
        jpeg_screen = encode_frame(frame_screen, quality=85)

        # Alice sends both streams interleaved
        alice.send_video_frame(jpeg_cam, stream_type=STREAM_TYPE_VIDEO)
        alice.send_video_frame(jpeg_screen, stream_type=STREAM_TYPE_SCREEN)

        # Wait for delivery and reassembly
        deadline = asyncio.get_event_loop().time() + 2.0
        while asyncio.get_event_loop().time() < deadline and (len(received_video) == 0 or len(received_screen) == 0):
            await asyncio.sleep(0.05)

        assert len(received_video) >= 1, "Bob did not receive webcam video frame"
        assert len(received_screen) >= 1, "Bob did not receive screen share frame"

        # Verify decoded dimensions match sources
        dec_cam = decode_frame(received_video[0])
        dec_screen = decode_frame(received_screen[0])

        assert dec_cam.shape == (240, 320, 3)
        assert dec_screen.shape == (480, 640, 3)

    finally:
        alice.close()
        bob.close()
        relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_host_kick_permission_enforcement(tmp_path):
    """Verify host can kick participant, non-host cannot kick, and kicked peer receives notification."""
    tcp_port = 9443
    udp_port = 9014
    db_file = tmp_path / "test_kick.db"
    tcp_server, udp_relay, db, room_mgr = await setup_test_environment(tcp_port, udp_port, str(db_file))

    cli_host = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
    cli_bob = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
    cli_charlie = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))

    try:
        await cli_host.connect()
        await cli_bob.connect()
        await cli_charlie.connect()

        h_ctrl = ClientControlHandler(cli_host)
        b_ctrl = ClientControlHandler(cli_bob)
        c_ctrl = ClientControlHandler(cli_charlie)

        await h_ctrl.register("host_user", "Pass123!")
        await h_ctrl.login("host_user", "Pass123!")

        await b_ctrl.register("bob_user", "Pass123!")
        await b_ctrl.login("bob_user", "Pass123!")

        await c_ctrl.register("charlie_user", "Pass123!")
        await c_ctrl.login("charlie_user", "Pass123!")

        # Host creates room
        res = await h_ctrl.create_room("Kick Test Room")
        room_id = res["payload"]["room_id"]

        await h_ctrl.join_room(room_id)
        await b_ctrl.join_room(room_id)
        await c_ctrl.join_room(room_id)

        # 1. Non-host Bob tries to kick Charlie -> must be rejected
        kick_attempts = []
        async def on_bob_msg(m):
            if m.get("payload", {}).get("error") == "PERMISSION_DENIED":
                kick_attempts.append("REJECTED")

        cli_bob.set_message_handler(on_bob_msg)
        await b_ctrl.kick_participant(c_ctrl.user_id)
        await asyncio.sleep(0.1)

        assert "REJECTED" in kick_attempts

        # Charlie should still be in room
        room = room_mgr.get_room(room_id)
        assert c_ctrl.user_id in room.participants

        # 2. Host kicks Charlie -> succeeds
        charlie_notifications = []
        async def on_charlie_msg(m):
            charlie_notifications.append(m.get("payload", {}).get("error"))

        cli_charlie.set_message_handler(on_charlie_msg)
        await h_ctrl.kick_participant(c_ctrl.user_id)
        await asyncio.sleep(0.1)

        # Charlie was removed from room
        assert c_ctrl.user_id not in room.participants
        assert "KICKED_BY_HOST" in charlie_notifications

    finally:
        await cli_host.close()
        await cli_bob.close()
        await cli_charlie.close()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_host_migration_on_leave(tmp_path):
    """Verify that when host leaves the room, host status migrates to next remaining participant."""
    tcp_port = 9444
    udp_port = 9015
    db_file = tmp_path / "test_migration.db"
    tcp_server, udp_relay, db, room_mgr = await setup_test_environment(tcp_port, udp_port, str(db_file))

    cli_host = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
    cli_bob = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))

    try:
        await cli_host.connect()
        await cli_bob.connect()

        h_ctrl = ClientControlHandler(cli_host)
        b_ctrl = ClientControlHandler(cli_bob)

        await h_ctrl.register("mig_host", "Pass123!")
        await h_ctrl.login("mig_host", "Pass123!")

        await b_ctrl.register("mig_bob", "Pass123!")
        await b_ctrl.login("mig_bob", "Pass123!")

        res = await h_ctrl.create_room("Migration Room")
        room_id = res["payload"]["room_id"]

        await h_ctrl.join_room(room_id)
        await b_ctrl.join_room(room_id)

        room = room_mgr.get_room(room_id)
        assert room.host_user_id == h_ctrl.user_id

        # Host leaves
        await h_ctrl.leave_room()
        await asyncio.sleep(0.1)

        # Bob should now be host
        assert room.host_user_id == b_ctrl.user_id
        bob_part = room.participants[b_ctrl.user_id]
        assert bob_part.is_host is True

    finally:
        await cli_host.close()
        await cli_bob.close()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_host_end_room_broadcast(tmp_path):
    """Verify host end room sends ROOM_ENDED to all participants and closes room."""
    tcp_port = 9445
    udp_port = 9016
    db_file = tmp_path / "test_end.db"
    tcp_server, udp_relay, db, room_mgr = await setup_test_environment(tcp_port, udp_port, str(db_file))

    cli_host = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))
    cli_bob = AsyncTCPClient(HOST, tcp_port, ssl_context=create_client_ssl_context(CA_CERT))

    try:
        await cli_host.connect()
        await cli_bob.connect()

        h_ctrl = ClientControlHandler(cli_host)
        b_ctrl = ClientControlHandler(cli_bob)

        await h_ctrl.register("end_host", "Pass123!")
        await h_ctrl.login("end_host", "Pass123!")

        await b_ctrl.register("end_bob", "Pass123!")
        await b_ctrl.login("end_bob", "Pass123!")

        res = await h_ctrl.create_room("Ending Room")
        room_id = res["payload"]["room_id"]

        await h_ctrl.join_room(room_id)
        await b_ctrl.join_room(room_id)

        bob_room_ended = []
        async def on_bob_msg(m):
            if m.get("message_type") == MSG_ROOM_STATE and m.get("payload", {}).get("status") == "ROOM_ENDED":
                bob_room_ended.append(True)

        cli_bob.set_message_handler(on_bob_msg)

        # Host ends room
        await h_ctrl.end_room()
        await asyncio.sleep(0.1)

        assert len(bob_room_ended) == 1
        assert room_mgr.get_room(room_id) is None

    finally:
        await cli_host.close()
        await cli_bob.close()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.02)
