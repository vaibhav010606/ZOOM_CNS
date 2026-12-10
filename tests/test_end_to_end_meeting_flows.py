"""
End-to-End Integration Tests for Meeting Control & Key Exchange Flows
Verifies through real LocalMediaAgent + WebSocket bridge + TLS TCP + UDP Relay:
  1. Normal meetings exchange random per-room media keys via X25519 (not derived from room_id).
  2. Host kick removes the guest, triggers 'kicked' on the guest bridge, and rotates the media key.
  3. Host migration on host leave transfers host role and notifies remaining participants.
  4. Host end room broadcasts 'room_ended' to guest bridge and cleans up room state.
"""

import asyncio
import hashlib
import json
import pytest
from websockets.asyncio.client import connect

from server.control.tcp_server import AsyncTCPServer
from server.control.message_handler import ControlHandler
from server.database.db import Database
from server.media.udp_relay import UDPRelayServer
from server.rooms.room_manager import RoomManager
from server.security.tls_context import create_server_ssl_context
from client_agent.agent import LocalMediaAgent
from shared.constants import STREAM_TYPE_AUDIO


CA_CERT = "certificates/ca.crt"
SERVER_CERT = "certificates/server.crt"
SERVER_KEY = "certificates/server.key"
TOKEN = "test_bridge_token"


async def _ws_auth(ws):
    await ws.send(json.dumps({"action": "auth", "token": TOKEN}))
    resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
    assert resp["type"] == "auth_ok"


async def _ws_action(ws, action, **params):
    await ws.send(json.dumps({"action": action, **params}))
    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
        if msg.get("type") == "action_response" and msg.get("action") == action:
            return msg


async def _wait_for_event(ws, event_type, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        assert remaining > 0, f"Timed out waiting for event '{event_type}'"
        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
        if msg.get("type") == event_type:
            return msg


async def _spawn_stack(tmp_path):
    db = Database(f"sqlite:///{tmp_path / 'e2e.db'}")
    room_mgr = RoomManager()
    server_ssl = create_server_ssl_context(SERVER_CERT, SERVER_KEY)
    tcp_server = AsyncTCPServer(host="127.0.0.1", port=0, ssl_context=server_ssl)
    ControlHandler(tcp_server, database=db, room_manager=room_mgr, udp_relay_port=0)
    await tcp_server.start()
    tcp_port = tcp_server._server.sockets[0].getsockname()[1]

    udp_relay = UDPRelayServer(host="127.0.0.1", port=0)
    await udp_relay.start()
    udp_port = udp_relay.transport.get_extra_info("sockname")[1]
    tcp_server._message_handlers["JOIN_ROOM"].__self__.udp_relay_port = udp_port

    return tcp_server, udp_relay, room_mgr, tcp_port, udp_port


async def _spawn_agent(tcp_port, udp_port, ws_port):
    agent = LocalMediaAgent(
        tcp_host="127.0.0.1",
        tcp_port=tcp_port,
        ca_cert_path=CA_CERT,
        udp_relay_host="127.0.0.1",
        udp_relay_port=udp_port,
        ws_host="127.0.0.1",
        ws_port=ws_port,
        bridge_token=TOKEN,
        video_device_index=-1,
        check_hostname=True,
    )
    # Prevent hardware audio capture/playback from interfering in headless test runs
    agent.audio_capture.start = lambda *a, **kw: None
    agent.audio_playback.start = lambda *a, **kw: None
    agent.video_capture.start = lambda *a, **kw: None
    await agent.start()
    return agent


@pytest.mark.asyncio
async def test_x25519_key_exchange_kick_and_host_end(tmp_path):
    """Verify X25519 room key negotiation, host kick (via numeric or user ID), key rotation, and end_room."""
    tcp_server, udp_relay, room_mgr, tcp_port, udp_port = await _spawn_stack(tmp_path)
    host_agent = await _spawn_agent(tcp_port, udp_port, 8911)
    guest_agent = await _spawn_agent(tcp_port, udp_port, 8912)
    guest2_agent = await _spawn_agent(tcp_port, udp_port, 8913)

    try:
        async with (
            connect("ws://127.0.0.1:8911") as ws_host,
            connect("ws://127.0.0.1:8912") as ws_guest,
            connect("ws://127.0.0.1:8913") as ws_guest2,
        ):
            await _ws_auth(ws_host)
            await _ws_auth(ws_guest)
            await _ws_auth(ws_guest2)

            for ws, uname in ((ws_host, "alice"), (ws_guest, "bob"), (ws_guest2, "charlie")):
                assert (await _ws_action(ws, "register", username=uname, password="Password123!"))["success"]
                assert (await _ws_action(ws, "login", username=uname, password="Password123!"))["success"]

            created = await _ws_action(ws_host, "create_room", title="Key Exchange Room")
            assert created["success"]
            room_id = created["data"]["room_id"]

            j_host = await _ws_action(ws_host, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            j_guest = await _ws_action(ws_guest, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            j_guest2 = await _ws_action(ws_guest2, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            assert j_host["success"] and j_guest["success"] and j_guest2["success"]

            # 1. Verify X25519 random room key (not SHA256 of room_id) and wrapped fields stripped from browser response
            legacy_derived = hashlib.sha256(f"cns_room_key_{room_id}".encode("utf-8")).digest()
            room = room_mgr.get_room(room_id)
            assert host_agent.crypto_engine.room_key == room.media_key
            assert guest_agent.crypto_engine.room_key == room.media_key
            assert guest2_agent.crypto_engine.room_key == room.media_key
            assert room.media_key != legacy_derived
            assert "wrapped_media_key" not in j_host["data"]
            assert "media_server_public_key" not in j_host["data"]

            # Verify encrypted UDP audio delivery under negotiated X25519 room key
            received_audio = []
            guest_agent.udp_client.register_stream_listener(
                STREAM_TYPE_AUDIO, lambda h, p: received_audio.append(p)
            )
            host_agent.udp_client.send_media(STREAM_TYPE_AUDIO, b"hello-x25519")
            await asyncio.sleep(0.1)
            assert received_audio == [b"hello-x25519"]

            # 2. Host kicks Guest 2 (charlie), testing numeric_id fallback resolution too
            charlie_numeric = j_guest2["data"]["participant"]["numeric_id"]
            kick_resp = await _ws_action(ws_host, "host_kick", target_user_id=str(charlie_numeric))
            assert kick_resp["success"]

            kicked_event = await _wait_for_event(ws_guest2, "kicked")
            assert "removed" in kicked_event["message"].lower()
            assert guest2_agent.control.current_room_id is None
            assert guest2_agent.udp_client is None

            left_event = await _wait_for_event(ws_host, "participant_left")
            assert left_event["reason"] == "KICKED_BY_HOST"
            assert left_event["numeric_id"] == charlie_numeric

            # Media key rotated to epoch 2 for remaining participants
            await asyncio.sleep(0.1)
            assert room.media_epoch == 2
            assert host_agent.crypto_engine.epoch == 2
            assert guest_agent.crypto_engine.epoch == 2
            assert host_agent.crypto_engine.room_key == guest_agent.crypto_engine.room_key == room.media_key

            # 3. Host ends meeting for all -> guest receives room_ended and clears room state
            end_resp = await _ws_action(ws_host, "host_end_room")
            assert end_resp["success"]

            ended_event = await _wait_for_event(ws_guest, "room_ended")
            assert "ended" in ended_event["message"].lower()
            assert guest_agent.control.current_room_id is None
            assert guest_agent.udp_client is None
            assert room_mgr.get_room(room_id) is None
    finally:
        await host_agent.stop()
        await guest_agent.stop()
        await guest2_agent.stop()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_host_transfer_updates_new_host_agent_and_browser_event(tmp_path):
    """Verify leaving host transfers host_user_id and updates new host agent state."""
    tcp_server, udp_relay, room_mgr, tcp_port, udp_port = await _spawn_stack(tmp_path)
    host_agent = await _spawn_agent(tcp_port, udp_port, 8914)
    guest_agent = await _spawn_agent(tcp_port, udp_port, 8915)

    try:
        async with (
            connect("ws://127.0.0.1:8914") as ws_host,
            connect("ws://127.0.0.1:8915") as ws_guest,
        ):
            await _ws_auth(ws_host)
            await _ws_auth(ws_guest)

            assert (await _ws_action(ws_host, "register", username="h1", password="Password123!"))["success"]
            assert (await _ws_action(ws_host, "login", username="h1", password="Password123!"))["success"]
            assert (await _ws_action(ws_guest, "register", username="g1", password="Password123!"))["success"]
            g_login = await _ws_action(ws_guest, "login", username="g1", password="Password123!")
            assert g_login["success"]
            guest_user_id = g_login["data"]["user_id"]

            room_id = (await _ws_action(ws_host, "create_room", title="Transfer Room"))["data"]["room_id"]
            assert (await _ws_action(ws_host, "join_room", room_id=room_id, audio_muted=True, video_muted=True))["success"]
            assert (await _ws_action(ws_guest, "join_room", room_id=room_id, audio_muted=True, video_muted=True))["success"]
            assert guest_agent.control.is_host is False

            # Host leaves -> guest becomes host
            assert (await _ws_action(ws_host, "leave_room"))["success"]
            left_event = await _wait_for_event(ws_guest, "participant_left")
            assert left_event["host_user_id"] == guest_user_id
            assert guest_agent.control.is_host is True

            # Promoted host can now end the room for all
            assert (await _ws_action(ws_guest, "host_end_room"))["success"]
            await asyncio.sleep(0.1)
            assert room_mgr.get_room(room_id) is None
    finally:
        await host_agent.stop()
        await guest_agent.stop()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_host_approval_waiting_room_admit_decline_and_cancel(tmp_path):
    """Verify require_approval flow: decline, cancel, admit with X25519 key delivery, and UDP media."""
    tcp_server, udp_relay, room_mgr, tcp_port, udp_port = await _spawn_stack(tmp_path)
    host_agent = await _spawn_agent(tcp_port, udp_port, 8916)
    guest_agent = await _spawn_agent(tcp_port, udp_port, 8917)
    guest2_agent = await _spawn_agent(tcp_port, udp_port, 8918)

    try:
        async with (
            connect("ws://127.0.0.1:8916") as ws_host,
            connect("ws://127.0.0.1:8917") as ws_guest,
            connect("ws://127.0.0.1:8918") as ws_guest2,
        ):
            await _ws_auth(ws_host)
            await _ws_auth(ws_guest)
            await _ws_auth(ws_guest2)

            for ws, uname in ((ws_host, "ap_host"), (ws_guest, "ap_bob"), (ws_guest2, "ap_carol")):
                assert (await _ws_action(ws, "register", username=uname, password="Password123!"))["success"]
                assert (await _ws_action(ws, "login", username=uname, password="Password123!"))["success"]

            created = await _ws_action(ws_host, "create_room", title="Approval Room", require_approval=True)
            assert created["success"]
            assert created["data"]["require_approval"] is True
            room_id = created["data"]["room_id"]

            assert (await _ws_action(ws_host, "join_room", room_id=room_id, audio_muted=True, video_muted=True))["success"]

            # Guest 1 requests entry -> WAITING_APPROVAL (not yet in room or holding key)
            j_bob = await _ws_action(ws_guest, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            assert j_bob["success"]
            assert j_bob["data"]["status"] == "WAITING_APPROVAL"
            assert guest_agent.control.current_room_id is None
            assert guest_agent.crypto_engine is None

            req1 = await _wait_for_event(ws_host, "join_approval_request")
            assert req1["username"] == "ap_bob"

            # Host declines Guest 1
            assert (await _ws_action(ws_host, "host_approve_join", target_user_id=req1["user_id"], approved=False))["success"]
            declined = await _wait_for_event(ws_guest, "join_declined")
            assert declined["reason"] == "HOST_DECLINED"
            assert guest_agent.control.current_room_id is None

            # Guest 2 requests entry, then cancels
            j_carol_cancel = await _ws_action(ws_guest2, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            assert j_carol_cancel["data"]["status"] == "WAITING_APPROVAL"
            req2 = await _wait_for_event(ws_host, "join_approval_request")
            assert req2["username"] == "ap_carol"
            assert (await _ws_action(ws_guest2, "cancel_join_request", room_id=room_id))["success"]
            updated = await _wait_for_event(ws_host, "pending_list_updated")
            assert updated["pending_requests"] == []

            # Guest 1 requests entry again -> Host admits -> Guest 1 gets X25519 key & enters call
            j_bob2 = await _ws_action(ws_guest, "join_room", room_id=room_id, audio_muted=True, video_muted=True)
            assert j_bob2["data"]["status"] == "WAITING_APPROVAL"
            req3 = await _wait_for_event(ws_host, "join_approval_request")

            assert (await _ws_action(ws_host, "host_approve_join", target_user_id=req3["user_id"], approved=True))["success"]
            approved = await _wait_for_event(ws_guest, "join_approved")
            assert approved["participant"]["username"] == "ap_bob"
            assert "wrapped_media_key" not in approved

            room = room_mgr.get_room(room_id)
            assert guest_agent.control.current_room_id == room_id
            assert guest_agent.crypto_engine.room_key == room.media_key

            # Verify encrypted UDP audio works once admitted
            received_audio = []
            guest_agent.udp_client.register_stream_listener(
                STREAM_TYPE_AUDIO, lambda h, p: received_audio.append(p)
            )
            host_agent.udp_client.send_media(STREAM_TYPE_AUDIO, b"admitted-audio")
            await asyncio.sleep(0.1)
            assert received_audio == [b"admitted-audio"]
    finally:
        await host_agent.stop()
        await guest_agent.stop()
        await guest2_agent.stop()
        await tcp_server.stop()
        udp_relay.close()
        await asyncio.sleep(0.05)
