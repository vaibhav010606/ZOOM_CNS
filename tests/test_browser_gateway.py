"""
Tests for Multi-User Browser WebSocket Gateway and Frontend Gateway Assets
Verifies:
1. BrowserGatewayServer bridges two concurrent browser tabs to CentralServerDaemon.
2. Video frames and 48 kHz PCM audio frames flow end-to-end through encrypted UDP relay.
3. Disconnecting a browser tab cleanly leaves the room and notifies peers.
4. New frontend assets (config.js, browser_audio.js) have balanced delimiters.
"""

import asyncio
import base64
import json
import os
import struct
import pytest
from websockets.asyncio.client import connect

from server.main import CentralServerDaemon
from server.browser_gateway import BrowserGatewayServer


async def _recv_until(ws, predicate, timeout: float = 5.0) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for matching WebSocket message")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        msg = json.loads(raw)
        if predicate(msg):
            return msg


@pytest.mark.asyncio
async def test_browser_gateway_two_user_video_and_audio_relay(tmp_path):
    db_file = tmp_path / "gateway_test.db"
    daemon = CentralServerDaemon(
        tcp_host="127.0.0.1",
        tcp_port=9570,
        udp_host="127.0.0.1",
        udp_port=9571,
        cert_path="certificates/server.crt",
        key_path="certificates/server.key",
        db_url=f"sqlite:///{db_file}",
    )
    # Force local SQLite auth in test regardless of .env
    daemon.handler.use_supabase_auth = False
    await daemon.start()

    gateway = BrowserGatewayServer(
        ws_host="127.0.0.1",
        ws_port=0,
        tcp_host="127.0.0.1",
        tcp_port=9570,
        udp_host="127.0.0.1",
        udp_port=9571,
        ca_cert_path="certificates/ca.crt",
        check_hostname=True,
    )
    await gateway.start()
    uri = f"ws://127.0.0.1:{gateway.port}"

    try:
        async with connect(uri) as ws1, connect(uri) as ws2:
            for ws in (ws1, ws2):
                await ws.send(json.dumps({"action": "auth", "token": ""}))
                auth_resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                assert auth_resp["type"] == "auth_ok"
                assert auth_resp["mode"] == "browser_gateway"

            # Register & login user1 and user2
            for ws, uname in ((ws1, "alice_gw"), (ws2, "bob_gw")):
                await ws.send(json.dumps({"action": "register", "username": uname, "password": "Password123!"}))
                reg = await _recv_until(ws, lambda m: m.get("type") == "action_response" and m.get("action") == "register")
                assert reg["success"] is True

                await ws.send(json.dumps({"action": "login", "username": uname, "password": "Password123!"}))
                login = await _recv_until(ws, lambda m: m.get("type") == "action_response" and m.get("action") == "login")
                assert login["success"] is True

            # Alice creates & joins room
            await ws1.send(json.dumps({"action": "create_room", "title": "Gateway Room", "room_id": "gw-room-1"}))
            cresp = await _recv_until(ws1, lambda m: m.get("type") == "action_response" and m.get("action") == "create_room")
            assert cresp["success"] is True

            await ws1.send(json.dumps({"action": "join_room", "room_id": "gw-room-1"}))
            j1 = await _recv_until(ws1, lambda m: m.get("type") == "action_response" and m.get("action") == "join_room")
            assert j1["success"] is True

            # Bob joins room
            await ws2.send(json.dumps({"action": "join_room", "room_id": "gw-room-1"}))
            j2 = await _recv_until(ws2, lambda m: m.get("type") == "action_response" and m.get("action") == "join_room")
            assert j2["success"] is True

            # Alice sends camera frame -> Bob receives remote_video_frame
            jpeg_bytes = b"\xff\xd8\xff\xe0" + b"test_jpeg_frame" * 5
            await ws1.send(json.dumps({
                "action": "send_camera_frame",
                "frame_data": "data:image/jpeg;base64," + base64.b64encode(jpeg_bytes).decode("ascii"),
            }))
            rvideo = await _recv_until(ws2, lambda m: m.get("type") == "remote_video_frame")
            decoded_video = base64.b64decode(rvideo["frame_data"].split(",", 1)[1])
            assert decoded_video == jpeg_bytes

            # Alice sends 20 ms PCM16 audio frame -> Bob receives remote_audio_frame
            pcm_samples = [1000 if i % 2 == 0 else -1000 for i in range(960)]
            pcm_bytes = struct.pack("<960h", *pcm_samples)
            await ws1.send(json.dumps({
                "action": "send_audio_frame",
                "audio_data": base64.b64encode(pcm_bytes).decode("ascii"),
            }))
            raudio = await _recv_until(ws2, lambda m: m.get("type") == "remote_audio_frame")
            assert raudio["sample_rate"] == 48000
            decoded_pcm = base64.b64decode(raudio["audio_data"])
            assert len(decoded_pcm) == 1920

            # Closing Alice's WebSocket triggers participant_left for Bob
            await ws1.close()
            left_msg = await _recv_until(ws2, lambda m: m.get("type") == "participant_left")
            assert left_msg.get("username") == "alice_gw"
    finally:
        await gateway.stop()
        await daemon.stop()


def test_new_frontend_gateway_assets_balanced():
    frontend_dir = os.path.abspath("frontend")
    for js_name in ("config.js", "browser_audio.js"):
        path = os.path.join(frontend_dir, "js", js_name)
        assert os.path.exists(path)
        code = open(path, "r", encoding="utf-8").read()
        assert code.count("{") == code.count("}")
        assert code.count("(") == code.count(")")
        assert code.count("[") == code.count("]")
