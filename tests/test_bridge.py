"""
Phase 8 Test Suite: Browser WebSocket Bridge & Local Media Agent Integration

Tests in this file:
  1. test_bridge_auth_handshake_success   — Browser presents correct token -> auth_ok
  2. test_bridge_auth_handshake_failure   — Browser presents wrong token -> auth_error and closed
  3. test_bridge_action_dispatch          — Authenticated browser dispatches action -> handler replies
  4. test_bridge_media_streaming          — Agent pushes local/remote JPEG -> browser receives Base64
  5. test_bridge_screen_frame_reception   — Browser sends screen frame -> agent receives and decodes
  6. test_local_media_agent_lifecycle     — Agent starts bridge and responds to browser commands
"""

import asyncio
import base64
import json
import pytest
import websockets
from websockets.asyncio.client import connect

from client_agent.bridge.local_ws import LocalWebSocketBridge
from client_agent.agent import LocalMediaAgent


TEST_WS_HOST = "127.0.0.1"
TEST_WS_PORT = 8877
TEST_TOKEN = "test_secret_token_12345"


@pytest.mark.asyncio
async def test_bridge_auth_handshake_success():
    """Verify that a browser presenting the correct bridge token is authenticated."""
    bridge = LocalWebSocketBridge(
        host=TEST_WS_HOST,
        port=TEST_WS_PORT,
        bridge_token=TEST_TOKEN,
    )
    await bridge.start()

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT}"
    try:
        async with connect(uri) as ws:
            # 1. Send auth command
            await ws.send(json.dumps({"action": "auth", "token": TEST_TOKEN}))
            raw_resp = await asyncio.wait_for(ws.recv(), timeout=2.0)
            resp = json.loads(raw_resp)

            assert resp.get("type") == "auth_ok"
            assert "Authenticated" in resp.get("message", "")
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_bridge_auth_handshake_failure():
    """Verify that a browser presenting an invalid token is rejected and disconnected."""
    bridge = LocalWebSocketBridge(
        host=TEST_WS_HOST,
        port=TEST_WS_PORT + 1,
        bridge_token=TEST_TOKEN,
    )
    await bridge.start()

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT + 1}"
    try:
        async with connect(uri) as ws:
            # 1. Send bad token
            await ws.send(json.dumps({"action": "auth", "token": "invalid_wrong_token"}))
            raw_resp = await asyncio.wait_for(ws.recv(), timeout=2.0)
            resp = json.loads(raw_resp)

            assert resp.get("type") == "auth_error"

            # Connection should be closed by server with policy violation (1008)
            with pytest.raises(websockets.exceptions.ConnectionClosed):
                await asyncio.wait_for(ws.recv(), timeout=2.0)
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_bridge_action_dispatch():
    """Verify that high-level browser actions are properly routed to the action callback."""
    received_actions = []

    async def mock_action_handler(action: str, data: dict, ws):
        received_actions.append((action, data))
        await ws.send(json.dumps({
            "type": "action_response",
            "action": action,
            "success": True,
            "echo": data.get("payload_data"),
        }))

    bridge = LocalWebSocketBridge(
        host=TEST_WS_HOST,
        port=TEST_WS_PORT + 2,
        bridge_token=TEST_TOKEN,
        on_action_callback=mock_action_handler,
    )
    await bridge.start()

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT + 2}"
    try:
        async with connect(uri) as ws:
            # Auth first
            await ws.send(json.dumps({"action": "auth", "token": TEST_TOKEN}))
            auth_resp = json.loads(await ws.recv())
            assert auth_resp.get("type") == "auth_ok"

            # Dispatch action
            await ws.send(json.dumps({
                "action": "custom_test_action",
                "payload_data": "hello_from_browser",
            }))

            raw_resp = await asyncio.wait_for(ws.recv(), timeout=2.0)
            resp = json.loads(raw_resp)

            assert resp.get("type") == "action_response"
            assert resp.get("action") == "custom_test_action"
            assert resp.get("echo") == "hello_from_browser"
            assert len(received_actions) == 1
            assert received_actions[0][0] == "custom_test_action"
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_bridge_media_streaming():
    """Verify that local and remote video frames are streamed to the browser as base64."""
    bridge = LocalWebSocketBridge(
        host=TEST_WS_HOST,
        port=TEST_WS_PORT + 3,
        bridge_token=TEST_TOKEN,
    )
    await bridge.start()

    dummy_jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIFdummy_jpeg_data"

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT + 3}"
    try:
        async with connect(uri) as ws:
            await ws.send(json.dumps({"action": "auth", "token": TEST_TOKEN}))
            assert json.loads(await ws.recv()).get("type") == "auth_ok"

            # 1. Test local video frame broadcast
            await bridge.send_local_frame(dummy_jpeg)
            msg1 = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
            assert msg1.get("type") == "local_video_frame"
            assert msg1.get("frame_data").startswith("data:image/jpeg;base64,")

            b64_content = msg1["frame_data"].split(",", 1)[1]
            decoded = base64.b64decode(b64_content)
            assert decoded == dummy_jpeg

            # 2. Test remote video frame broadcast
            await bridge.send_remote_frame(sender_id=42, stream_type=2, jpeg_bytes=dummy_jpeg)
            msg2 = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
            assert msg2.get("type") == "remote_video_frame"
            assert msg2.get("sender_id") == 42
            assert msg2.get("stream_type") == 2
            assert msg2.get("frame_data").startswith("data:image/jpeg;base64,")
    finally:
        await bridge.stop()


@pytest.mark.asyncio
async def test_local_media_agent_lifecycle():
    """Verify LocalMediaAgent startup, bridge auth, mute toggles, and shutdown."""
    agent = LocalMediaAgent(
        tcp_host="127.0.0.1",
        tcp_port=8443,
        ca_cert_path=None,
        ws_host=TEST_WS_HOST,
        ws_port=TEST_WS_PORT + 4,
        bridge_token=TEST_TOKEN,
    )
    await agent.start()

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT + 4}"
    try:
        async with connect(uri) as ws:
            # 1. Auth
            await ws.send(json.dumps({"action": "auth", "token": TEST_TOKEN}))
            assert json.loads(await ws.recv()).get("type") == "auth_ok"

            # 2. Toggle audio
            await ws.send(json.dumps({"action": "toggle_audio", "muted": True}))
            resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
            assert resp.get("type") == "mute_state_updated"
            assert resp.get("audio_muted") is True
            assert agent.is_audio_muted is True

            # 3. Toggle video
            await ws.send(json.dumps({"action": "toggle_video", "muted": True}))
            resp2 = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
            assert resp2.get("type") == "mute_state_updated"
            assert resp2.get("video_muted") is True
            assert agent.is_video_muted is True

            # 4. Get stats
            await ws.send(json.dumps({"action": "get_stats"}))
            resp3 = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0))
            assert resp3.get("type") == "stats_update"
            assert "stats" in resp3
    finally:
        await agent.stop()


@pytest.mark.asyncio
async def test_bridge_screen_frame_reception():
    """Verify that browser screen capture base64 JPEG is unpacked and forwarded to UDP."""
    from unittest.mock import MagicMock
    agent = LocalMediaAgent(
        tcp_host="127.0.0.1",
        tcp_port=8443,
        ca_cert_path=None,
        ws_host=TEST_WS_HOST,
        ws_port=TEST_WS_PORT + 5,
        bridge_token=TEST_TOKEN,
    )
    await agent.start()

    # Mock udp_client
    mock_udp = MagicMock()
    agent.udp_client = mock_udp

    raw_jpeg = b"\xff\xd8\xff\xe0mock_screen_jpeg"
    b64_payload = "data:image/jpeg;base64," + base64.b64encode(raw_jpeg).decode("ascii")

    uri = f"ws://{TEST_WS_HOST}:{TEST_WS_PORT + 5}"
    try:
        async with connect(uri) as ws:
            await ws.send(json.dumps({"action": "auth", "token": TEST_TOKEN}))
            assert json.loads(await ws.recv()).get("type") == "auth_ok"

            await ws.send(json.dumps({
                "action": "send_screen_frame",
                "frame_data": b64_payload,
            }))

            # Allow loop to handle action
            await asyncio.sleep(0.1)

            assert mock_udp.send_video_frame.called
            args, kwargs = mock_udp.send_video_frame.call_args
            assert args[0] == raw_jpeg
            assert kwargs.get("stream_type") == 3  # STREAM_TYPE_SCREEN
    finally:
        await agent.stop()

