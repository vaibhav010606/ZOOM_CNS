"""
Integrated Local Media Agent
Coordinates all client-side subsystems:
1. TLS TCP Control Client & High-Level Control Handler
2. UDP Media Client (Audio, Video, Screen-sharing transmission & reception)
3. Cryptographic AEAD Engine & Anti-Replay Sliding Windows
4. G.711 mu-law Audio Capture, Playback, and Jitter Buffering
5. Video Capture, Fragmentation, and Multi-Sender Reassembly
6. Localhost WebSocket Bridge Server for the Browser Frontend
"""

import asyncio
import base64
import json
import logging
import os
import ssl
import time
from typing import Any, Dict, Optional

from shared.constants import (
    STREAM_TYPE_AUDIO,
    STREAM_TYPE_VIDEO,
    STREAM_TYPE_SCREEN,
)
from shared.messages import (
    create_message,
    MSG_CHAT,
    MSG_ERROR,
    MSG_PARTICIPANT_JOINED,
    MSG_PARTICIPANT_LEFT,
    MSG_ROOM_STATE,
    MSG_MUTE_STATE,
    MSG_HOST_KICK,
    MSG_HOST_END_ROOM,
    MSG_JOIN_APPROVAL_REQUEST,
)
from client_agent.control.tcp_client import AsyncTCPClient
from client_agent.control.control_handler import ClientControlHandler
from client_agent.security.tls_context import create_client_ssl_context
from client_agent.security.crypto_engine import MediaCryptoEngine
from client_agent.security.key_exchange import X25519KeyExchange
from client_agent.media.udp_client import AsyncUDPClient
from client_agent.media.audio_codec import AudioCodec
from client_agent.media.audio_capture import AudioCapture
from client_agent.media.audio_playback import AudioPlayback
from client_agent.media.jitter_buffer import JitterBuffer
from client_agent.media.video_capture import VideoCapture
from client_agent.media.frame_assembler import FrameAssembler
from client_agent.bridge.local_ws import LocalWebSocketBridge
from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

logger = logging.getLogger("local_media_agent")


class _NoOpMediaDevice:
    """Stub media device used in headless browser-gateway mode."""

    is_running = False

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def pause(self) -> None:
        return None

    def resume(self) -> None:
        return None


class LocalMediaAgent:
    """
    Local media daemon orchestrating real-time networking and local media devices.
    Bridges the browser GUI on localhost:8765 to the central conferencing servers.
    """

    def __init__(
        self,
        tcp_host: str = "127.0.0.1",
        tcp_port: int = 8443,
        ca_cert_path: Optional[str] = "certificates/ca.crt",
        udp_relay_host: str = "127.0.0.1",
        udp_relay_port: int = 9000,
        ws_host: str = "127.0.0.1",
        ws_port: int = 8765,
        bridge_token: Optional[str] = None,
        video_fps: float = 15.0,
        video_width: int = 640,
        video_height: int = 480,
        video_device_index: int = 0,
        check_hostname: Optional[bool] = None,
        ws_ssl_cert: Optional[str] = None,
        ws_ssl_key: Optional[str] = None,
        headless: bool = False,
        bridge: Optional[Any] = None,
    ):
        self.tcp_host = tcp_host
        self.tcp_port = tcp_port
        self.ca_cert_path = ca_cert_path
        self.udp_relay_host = udp_relay_host
        self.udp_relay_port = udp_relay_port
        self.headless = headless

        # 1. WebSocket Bridge (local daemon server or injected per-tab gateway adapter)
        self.bridge = bridge or LocalWebSocketBridge(
            host=ws_host,
            port=ws_port,
            bridge_token=bridge_token,
            ssl_cert=ws_ssl_cert,
            ssl_key=ws_ssl_key,
            on_action_callback=self._handle_browser_action,
        )

        # 2. TLS TCP Control Client
        if check_hostname is None:
            # Auto-disable hostname verification when connecting to external LAN/WAN IP
            check_hostname = (tcp_host in ("127.0.0.1", "localhost", "::1"))
        ssl_ctx = (
            create_client_ssl_context(ca_cert_path, check_hostname=check_hostname)
            if ca_cert_path and os.path.exists(ca_cert_path)
            else None
        )
        self.tcp_client = AsyncTCPClient(tcp_host, tcp_port, ssl_ctx)
        self.control = ClientControlHandler(self.tcp_client)

        # 3. Media Transports & Engines
        self.crypto_engine: Optional[MediaCryptoEngine] = None
        self._media_exchange = None
        self._media_room_id = None
        self._pending_join_exchange: Optional[X25519KeyExchange] = None
        self._pending_join_room_id: Optional[str] = None
        self.udp_client: Optional[AsyncUDPClient] = None

        # 4. Audio & Video Subsystems
        self.video_fps = video_fps
        self.video_width = video_width
        self.video_height = video_height
        if self.headless:
            self.jitter_buffer = None
            self.audio_capture = _NoOpMediaDevice()
            self.audio_playback = _NoOpMediaDevice()
            self.video_capture = _NoOpMediaDevice()
        else:
            self.jitter_buffer = JitterBuffer()
            self.audio_capture = AudioCapture(on_frame_callback=self._on_captured_audio_frame)
            self.audio_playback = AudioPlayback(jitter_buffer=self.jitter_buffer)
            self.video_capture = VideoCapture(
                device_index=video_device_index,
                fps=video_fps,
                width=video_width,
                height=video_height,
                on_frame_callback=self._on_captured_video_frame,
            )

        # State flags
        self.numeric_sender_id: int = 0
        self.numeric_room_id: int = 0
        self.is_audio_muted: bool = False
        self.is_video_muted: bool = False
        self._account_browser: Optional[ServerConnection] = None
        self._browser_action_lock = asyncio.Lock()
        self._browser_capturing_camera: bool = False
        self._last_browser_frame_time: float = 0.0
        self._stats_task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False

    async def start(self) -> None:
        """Starts the WebSocket bridge and connects to the central TCP server."""
        self._running = True
        self._loop = asyncio.get_running_loop()

        # Start the WebSocket bridge for the browser
        await self.bridge.start()

        # Connect TCP control client
        self.tcp_client.set_message_handler(self._on_tcp_server_notification)
        try:
            await self.tcp_client.connect()
            logger.info(f"[+] Connected to TCP Control Server at {self.tcp_host}:{self.tcp_port}")
        except Exception as e:
            logger.warning(f"[!] Could not connect to TCP server initially: {e}")

        # Start periodic network stats reporter to browser
        self._stats_task = asyncio.create_task(self._periodic_stats_loop())

    async def stop(self) -> None:
        """Gracefully shuts down media devices, networking, and the bridge."""
        self._running = False
        if self._stats_task:
            self._stats_task.cancel()

        self.audio_capture.stop()
        self.audio_playback.stop()
        self.video_capture.stop()

        if self.headless and self._pending_join_room_id and self.tcp_client.is_connected:
            try:
                await self.control.cancel_join_request(self._pending_join_room_id)
            except Exception:
                pass
        if self.headless and self.control.current_room_id and self.tcp_client.is_connected:
            try:
                await self.control.leave_room()
            except Exception:
                pass

        if self.udp_client:
            self.udp_client.close()
            self.udp_client = None

        await self.tcp_client.close()
        await self.bridge.stop()
        logger.info("[*] Local Media Agent stopped.")

    # ----------------------------------------------------------------------
    # Browser Action Dispatcher
    # ----------------------------------------------------------------------

    async def _handle_browser_action(
        self, action: str, data: Dict[str, Any], websocket: ServerConnection
    ) -> None:
        """Keep meeting actions tied to the browser that signed into this agent."""
        async with self._browser_action_lock:
            if action == "login" and (self.control.current_room_id or self._pending_join_room_id):
                if self._account_browser and self._account_browser.state is State.OPEN:
                    await self._send_browser_error(
                        websocket, action, "Leave the meeting in the signed-in tab before switching accounts."
                    )
                    return
                if self._pending_join_room_id and self.tcp_client.is_connected:
                    await self.control.cancel_join_request(self._pending_join_room_id)
                self._pending_join_exchange = None
                self._pending_join_room_id = None
                await self._teardown_media_session()
                await self.control.leave_room()

            standalone_media_action = self._account_browser is None and action in (
                "toggle_audio", "toggle_video", "send_camera_frame",
                "send_screen_frame", "send_audio_frame", "stop_browser_camera", "get_stats",
            )
            if (
                action not in ("login", "register")
                and websocket is not self._account_browser
                and not standalone_media_action
            ):
                if action not in ("send_camera_frame", "send_screen_frame", "send_audio_frame", "stop_browser_camera"):
                    await self._send_browser_error(websocket, action, "Sign in again in this tab.")
                return

            await self._dispatch_browser_action(action, data, websocket)

    async def _send_browser_error(
        self, websocket: ServerConnection, action: str, message: str
    ) -> None:
        await websocket.send(json.dumps({
            "type": "action_response",
            "action": action,
            "success": False,
            "data": {"message": message},
        }))

    async def _dispatch_browser_action(
        self, action: str, data: Dict[str, Any], websocket: ServerConnection
    ) -> None:
        """Processes high-level commands arriving from the browser frontend."""
        logger.debug(f"[Browser -> Agent] Action: {action}")

        if action == "register":
            resp = await self.control.register(data.get("username", ""), data.get("password", ""))
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "register",
                "success": resp["payload"].get("status") == "OK",
                "data": resp["payload"],
            }))

        elif action == "login":
            resp = await self.control.login(data.get("username", ""), data.get("password", ""))
            success = resp["payload"].get("status") == "OK"
            if success:
                previous_browser = self._account_browser
                self._account_browser = websocket
                if previous_browser is not None and previous_browser is not websocket:
                    try:
                        await previous_browser.send(json.dumps({"type": "session_replaced"}))
                    except ConnectionClosed:
                        pass
                import zlib
                # Derive deterministic 32-bit numeric sender ID from user_id for UDP headers
                uid = resp["payload"].get("user_id", "")
                self.numeric_sender_id = zlib.crc32(uid.encode("utf-8")) & 0xFFFFFFFF
                resp["payload"]["numeric_id"] = self.numeric_sender_id
                resp["payload"]["browser_session_bound"] = True
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "login",
                "success": success,
                "data": resp["payload"],
            }))

        elif action == "create_room":
            resp = await self.control.create_room(
                data.get("title", "Meeting"),
                data.get("password"),
                require_approval=bool(data.get("require_approval", False)),
                room_id=data.get("room_id"),
                max_participants=data.get("max_participants"),
                allow_host_controls=bool(data.get("allow_host_controls", True)),
            )
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "create_room",
                "success": resp["payload"].get("status") == "OK",
                "data": resp["payload"],
            }))

        elif action == "join_room":
            room_id_str = str(data.get("room_id", ""))
            password = data.get("password")
            audio_muted = bool(data.get("audio_muted", False))
            video_muted = bool(data.get("video_muted", False))
            exchange = X25519KeyExchange()
            resp = await self.control.join_room(
                room_id_str, password, audio_muted=audio_muted, video_muted=video_muted,
                media_public_key=base64.b64encode(exchange.public_bytes).decode("ascii"),
            )
            status = resp["payload"].get("status")
            success = status in ("OK", "WAITING_APPROVAL")

            if status == "OK":
                if self.udp_client:
                    await self._teardown_media_session()
                self._pending_join_exchange = None
                self._pending_join_room_id = None
                self.is_audio_muted = audio_muted
                self.is_video_muted = video_muted
                import zlib
                # Derive deterministic 32-bit numeric room ID for consistent UDP relay routing
                self.numeric_room_id = zlib.crc32(room_id_str.encode("utf-8")) & 0xFFFFFFFF
                response = resp["payload"]
                self.numeric_sender_id = response["participant"]["numeric_id"]
                self._media_exchange = exchange
                self._media_room_id = room_id_str
                room_key = self._unwrap_media_key(response)
                await self._setup_media_session(
                    self.numeric_room_id, self.numeric_sender_id, room_key, response["media_epoch"]
                )
                for field in ("wrapped_media_key", "media_server_public_key"):
                    response.pop(field)
            elif status == "WAITING_APPROVAL":
                self.is_audio_muted = audio_muted
                self.is_video_muted = video_muted
                self._pending_join_exchange = exchange
                self._pending_join_room_id = room_id_str
            else:
                self._pending_join_exchange = None
                self._pending_join_room_id = None

            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "join_room",
                "success": success,
                "data": resp["payload"],
            }))

        elif action == "cancel_join_request":
            target_room = data.get("room_id") or self._pending_join_room_id
            self._pending_join_exchange = None
            self._pending_join_room_id = None
            if target_room and self.tcp_client.is_connected:
                await self.control.cancel_join_request(str(target_room))
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "cancel_join_request",
                "success": True,
            }))

        elif action in ("leave_room", "logout"):
            if self._pending_join_room_id and self.tcp_client.is_connected:
                await self.control.cancel_join_request(self._pending_join_room_id)
            self._pending_join_exchange = None
            self._pending_join_room_id = None
            await self._teardown_media_session()
            await self.control.leave_room()
            if action == "logout":
                self._account_browser = None
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": action,
                "success": True,
            }))

        elif action == "toggle_audio":
            self.is_audio_muted = bool(data.get("muted", not self.is_audio_muted))
            if self.is_audio_muted:
                self.audio_capture.pause()
            elif self.udp_client:
                self.audio_capture.resume()
                if not self.audio_capture.is_running:
                    self.audio_capture.start()
            if self.tcp_client.is_connected and self.control.current_room_id:
                try:
                    await self.control.update_mute_state(self.is_audio_muted, self.is_video_muted)
                except Exception as e:
                    logger.debug(f"[!] Could not send mute update: {e}")
            await websocket.send(json.dumps({
                "type": "mute_state_updated",
                "action": action,
                "audio_muted": self.is_audio_muted,
                "video_muted": self.is_video_muted,
            }))

        elif action == "toggle_video":
            self.is_video_muted = bool(data.get("muted", not self.is_video_muted))
            if self.is_video_muted:
                self.video_capture.stop()
            elif self.udp_client:
                if self.video_capture.is_running:
                    self.video_capture.resume()
                else:
                    self.video_capture.start()
            if self.tcp_client.is_connected and self.control.current_room_id:
                try:
                    await self.control.update_mute_state(self.is_audio_muted, self.is_video_muted)
                except Exception as e:
                    logger.debug(f"[!] Could not send mute update: {e}")
            await websocket.send(json.dumps({
                "type": "mute_state_updated",
                "action": action,
                "audio_muted": self.is_audio_muted,
                "video_muted": self.is_video_muted,
            }))

        elif action == "send_chat":
            text = data.get("text", "")
            if text and self.control.current_room_id:
                chat_msg = create_message(
                    message_type=MSG_CHAT,
                    sender_id=self.control.user_id or "anonymous",
                    room_id=self.control.current_room_id,
                    payload={"text": text, "username": self.control.username or "User"},
                )
                await self.tcp_client.send_message(chat_msg)
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "send_chat",
                "success": True,
            }))

        elif action == "send_screen_frame":
            # Browser sends base64-encoded JPEG frame of captured display
            frame_data = data.get("frame_data", "")
            if frame_data and self.udp_client:
                if frame_data.startswith("data:image"):
                    frame_data = frame_data.split(",", 1)[1]
                try:
                    jpeg_bytes = base64.b64decode(frame_data)
                    self.udp_client.send_video_frame(jpeg_bytes, stream_type=STREAM_TYPE_SCREEN)
                except Exception as e:
                    logger.warning(f"[!] Screen frame decode/send error: {e}")

        elif action == "send_camera_frame":
            # Browser sends base64-encoded JPEG frame of its mobile/webcam
            frame_data = data.get("frame_data", "")
            if frame_data and self.udp_client and not self.is_video_muted:
                self._browser_capturing_camera = True
                self._last_browser_frame_time = time.monotonic()
                if frame_data.startswith("data:image"):
                    frame_data = frame_data.split(",", 1)[1]
                try:
                    jpeg_bytes = base64.b64decode(frame_data)
                    self.udp_client.send_video_frame(jpeg_bytes, stream_type=STREAM_TYPE_VIDEO)
                except Exception as e:
                    logger.warning(f"[!] Camera frame decode/send error: {e}")

        elif action == "stop_browser_camera":
            # Browser explicitly stopped its camera capture (fallback to DirectShow)
            self._browser_capturing_camera = False
            self._last_browser_frame_time = 0.0
            logger.info("[*] Browser camera capture ended; DirectShow hardware camera active.")

        elif action == "send_audio_frame":
            audio_b64 = data.get("audio_data", "")
            if audio_b64 and self.udp_client and not self.is_audio_muted:
                try:
                    pcm_bytes = base64.b64decode(audio_b64)
                    frame_bytes = 1920  # 960 mono int16 samples (20 ms @ 48 kHz)
                    for offset in range(0, len(pcm_bytes) - frame_bytes + 1, frame_bytes):
                        mulaw_data = AudioCodec.pcm_to_mulaw(pcm_bytes[offset:offset + frame_bytes])
                        self.udp_client.send_media(STREAM_TYPE_AUDIO, mulaw_data)
                except Exception as e:
                    logger.debug(f"[!] Browser audio decode/send error: {e}")

        elif action == "host_kick":
            target = data.get("target_user_id")
            target_numeric = data.get("target_numeric_id")
            if not self.control.current_room_id or (not target and target_numeric is None):
                await self._send_browser_error(websocket, "host_kick", "Cannot identify participant to remove.")
                return
            await self.control.kick_participant(target or "", target_numeric_id=target_numeric)
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "host_kick",
                "success": True,
            }))

        elif action == "host_end_room":
            await self.control.end_room()
            await self._teardown_media_session()
            self.control.current_room_id = None
            self.control.is_host = False
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "host_end_room",
                "success": True,
            }))

        elif action == "host_approve_join":
            target = data.get("target_user_id", "")
            approved = bool(data.get("approved", False))
            if not self.control.current_room_id or not target:
                await self._send_browser_error(websocket, "host_approve_join", "Cannot identify candidate.")
                return
            await self.control.approve_join(target, approved)
            await websocket.send(json.dumps({
                "type": "action_response",
                "action": "host_approve_join",
                "success": True,
            }))

        elif action == "get_stats":
            stats = self._collect_network_stats()
            await websocket.send(json.dumps({
                "type": "stats_update",
                "stats": stats,
            }))

    # ----------------------------------------------------------------------
    # Media Session Setup & Teardown
    # ----------------------------------------------------------------------

    def _unwrap_media_key(self, payload: dict) -> bytes:
        return self._media_exchange.unwrap_room_key(
            base64.b64decode(payload["media_server_public_key"], validate=True),
            base64.b64decode(payload["wrapped_media_key"], validate=True),
        )

    async def _setup_media_session(self, room_id: int, sender_id: int, room_key: bytes, epoch: int = 1) -> None:
        """Initializes UDP client, crypto engine, and starts audio/video loops."""
        logger.info(f"[+] Initializing media session for Room {room_id}, Sender {sender_id}")

        self.crypto_engine = MediaCryptoEngine(sender_id=sender_id, room_key=room_key, epoch=epoch)
        self.udp_client = AsyncUDPClient(
            relay_host=self.udp_relay_host,
            relay_port=self.udp_relay_port,
            room_id=room_id,
            sender_id=sender_id,
            crypto_engine=self.crypto_engine,
        )
        await self.udp_client.start()
        await self.udp_client.register_with_relay(timeout=2.0)

        # Wire UDP listeners
        self.udp_client.register_stream_listener(STREAM_TYPE_AUDIO, self._on_udp_audio_received)
        self.udp_client.register_stream_listener(STREAM_TYPE_VIDEO, self._on_udp_video_received)
        self.udp_client.register_stream_listener(STREAM_TYPE_SCREEN, self._on_udp_screen_received)

        # Start local capture & playback
        if not self.is_audio_muted:
            self.audio_capture.resume()
            if not self.audio_capture.is_running:
                self.audio_capture.start()

        if not self.audio_playback.is_running:
            self.audio_playback.start()

        if not self.is_video_muted:
            if not self.video_capture.is_running:
                self.video_capture.start()
            else:
                self.video_capture.resume()

    async def _teardown_media_session(self) -> None:
        """Halts all media streams and resets UDP client."""
        self.audio_capture.stop()
        self.audio_playback.stop()
        self.video_capture.stop()

        if self.udp_client:
            self.udp_client.close()
            self.udp_client = None
        self.crypto_engine = None
        self._media_exchange = None
        self._media_room_id = None

    # ----------------------------------------------------------------------
    # Real-Time Media Callbacks (Audio & Video)
    # ----------------------------------------------------------------------

    def _on_captured_audio_frame(self, mulaw_data: bytes) -> None:
        """Forward the mu-law frame produced by AudioCapture over UDP."""
        if self.is_audio_muted or not self.udp_client:
            return
        try:
            self.udp_client.send_media(STREAM_TYPE_AUDIO, mulaw_data)
        except Exception as e:
            logger.debug(f"[!] Audio send error: {e}")

    def _on_captured_video_frame(self, jpeg_bytes: bytes) -> None:
        """Callback from VideoCapture thread: preview to browser and transmit over UDP."""
        if not self.is_video_muted:
            # Check if browser is actively feeding live camera frames (< 2.0s since last frame)
            if self._browser_capturing_camera:
                if (time.monotonic() - getattr(self, "_last_browser_frame_time", 0.0)) > 2.0:
                    self._browser_capturing_camera = False
                    logger.info("[*] Browser camera stream timed out; resumed DirectShow physical camera stream.")
                else:
                    return  # Browser is actively streaming its own live camera frames directly

            # 1. Preview frame to local browser UI via main event loop
            if self._running and self.bridge and self._loop and not self._loop.is_closed():
                try:
                    asyncio.run_coroutine_threadsafe(
                        self.bridge.send_local_frame(jpeg_bytes),
                        self._loop,
                    )
                except Exception as e:
                    logger.debug(f"[!] Local video preview dispatch error: {e}")

            # 2. Fragment, encrypt, and send over UDP
            if self.udp_client:
                try:
                    self.udp_client.send_video_frame(jpeg_bytes, stream_type=STREAM_TYPE_VIDEO)
                except Exception as e:
                    logger.debug(f"[!] Video send error: {e}")

    def _on_udp_audio_received(self, header: dict, payload: bytes) -> None:
        """Incoming UDP audio: decompress and push to jitter buffer or browser audio."""
        pcm_bytes = AudioCodec.mulaw_to_pcm(payload)
        if self.headless and hasattr(self.bridge, "send_remote_audio"):
            if self._running and self._loop and not self._loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    self.bridge.send_remote_audio(header["sender_id"], pcm_bytes),
                    self._loop,
                )
        elif self.jitter_buffer is not None:
            self.jitter_buffer.push(header["sequence_number"], pcm_bytes)

    def _on_udp_video_received(self, header: dict, payload: bytes) -> None:
        """Incoming UDP video fragment: feed assembler -> stream completed JPEG to browser."""
        if not self.udp_client:
            return
        assembler = self.udp_client.get_frame_assembler(STREAM_TYPE_VIDEO)
        complete_jpeg = assembler.add_fragment(
            sender_id=header["sender_id"],
            frame_id=header["frame_id"],
            fragment_index=header["fragment_index"],
            total_fragments=header["total_fragments"],
            payload=payload,
        )
        if complete_jpeg and self._running and self.bridge:
            if self._loop and not self._loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    self.bridge.send_remote_frame(header["sender_id"], STREAM_TYPE_VIDEO, complete_jpeg),
                    self._loop,
                )

    def _on_udp_screen_received(self, header: dict, payload: bytes) -> None:
        """Incoming UDP screen fragment: feed assembler -> stream completed JPEG to browser."""
        if not self.udp_client:
            return
        assembler = self.udp_client.get_frame_assembler(STREAM_TYPE_SCREEN)
        complete_jpeg = assembler.add_fragment(
            sender_id=header["sender_id"],
            frame_id=header["frame_id"],
            fragment_index=header["fragment_index"],
            total_fragments=header["total_fragments"],
            payload=payload,
        )
        if complete_jpeg and self._running and self.bridge:
            if self._loop and not self._loop.is_closed():
                asyncio.run_coroutine_threadsafe(
                    self.bridge.send_remote_frame(header["sender_id"], STREAM_TYPE_SCREEN, complete_jpeg),
                    self._loop,
                )

    # ----------------------------------------------------------------------
    # TCP Control Server Notifications
    # ----------------------------------------------------------------------

    async def _on_tcp_server_notification(self, msg: Dict[str, Any]) -> None:
        """Handles asynchronous broadcasts from the central TCP server."""
        mtype = msg.get("message_type")
        payload = msg.get("payload", {})

        if mtype == MSG_CHAT:
            await self.bridge.send_event("chat_message", payload)

        elif mtype == MSG_JOIN_APPROVAL_REQUEST:
            await self.bridge.send_event("join_approval_request", payload)

        elif mtype == MSG_ROOM_STATE and payload.get("status") == "MEDIA_KEY_UPDATED":
            if (msg.get("room_id") == self._media_room_id and self.crypto_engine
                    and payload["media_epoch"] > self.crypto_engine.epoch):
                self.crypto_engine.set_room_key(
                    self._unwrap_media_key(payload), payload["media_epoch"], grace_period_seconds=0,
                )
        elif mtype == MSG_ROOM_STATE and payload.get("status") == "PENDING_LIST_UPDATED":
            await self.bridge.send_event("pending_list_updated", payload)
        elif mtype == MSG_ROOM_STATE and payload.get("status") == "JOIN_APPROVED":
            room_id_str = str(msg.get("room_id") or "")
            if room_id_str == self._pending_join_room_id and self._pending_join_exchange is not None:
                if self.udp_client:
                    await self._teardown_media_session()
                import zlib
                self.numeric_room_id = zlib.crc32(room_id_str.encode("utf-8")) & 0xFFFFFFFF
                self.numeric_sender_id = payload["participant"]["numeric_id"]
                self._media_exchange = self._pending_join_exchange
                self._media_room_id = room_id_str
                self._pending_join_exchange = None
                self._pending_join_room_id = None
                self.control.current_room_id = room_id_str
                self.control.is_host = bool(payload.get("participant", {}).get("is_host", False))
                room_key = self._unwrap_media_key(payload)
                await self._setup_media_session(
                    self.numeric_room_id, self.numeric_sender_id, room_key, payload["media_epoch"]
                )
                for field in ("wrapped_media_key", "media_server_public_key"):
                    payload.pop(field, None)
                await self.bridge.send_event("join_approved", payload)
        elif mtype == MSG_ROOM_STATE and payload.get("status") == "JOIN_DECLINED":
            self._pending_join_exchange = None
            self._pending_join_room_id = None
            await self.bridge.send_event("join_declined", payload)
        elif mtype == MSG_ROOM_STATE and payload.get("status") == "ROOM_ENDED":
            await self._handle_room_ended()
        elif mtype == MSG_ERROR:
            if payload.get("error") == "KICKED_BY_HOST":
                await self._handle_kicked()
            else:
                await self.bridge.send_event("server_error", payload)
        elif mtype in (MSG_PARTICIPANT_JOINED, MSG_PARTICIPANT_LEFT, MSG_ROOM_STATE, MSG_MUTE_STATE):
            if mtype == MSG_PARTICIPANT_LEFT and payload.get("host_user_id"):
                self.control.is_host = payload["host_user_id"] == self.control.user_id
            await self.bridge.send_event(mtype.lower(), payload)

        elif mtype == MSG_HOST_KICK:
            if payload.get("target_user_id") == self.control.user_id:
                await self._handle_kicked()

        elif mtype == MSG_HOST_END_ROOM:
            await self._handle_room_ended()

    async def _handle_kicked(self) -> None:
        await self._teardown_media_session()
        self.control.current_room_id = None
        self.control.is_host = False
        await self.bridge.send_event("kicked", {"message": "You were removed from the room by the host."})

    async def _handle_room_ended(self) -> None:
        was_in_room = self.control.current_room_id is not None
        await self._teardown_media_session()
        self.control.current_room_id = None
        self.control.is_host = False
        if was_in_room:
            await self.bridge.send_event("room_ended", {"message": "The meeting was ended by the host."})

    # ----------------------------------------------------------------------
    # Periodic Network Stats Loop
    # ----------------------------------------------------------------------

    async def _periodic_stats_loop(self) -> None:
        """Pushes UDP jitter and packet loss metrics to the browser every 2 seconds."""
        try:
            while self._running:
                await asyncio.sleep(2.0)
                if self.udp_client:
                    stats = self._collect_network_stats()
                    await self.bridge.send_event("stats_update", {"stats": stats})
        except asyncio.CancelledError:
            pass

    def _collect_network_stats(self) -> Dict[str, Any]:
        """Gathers aggregate and per-stream networking statistics."""
        if not self.udp_client:
            return {"active": False}

        streams = {}
        for (stype, sid), data in self.udp_client.stats.items():
            streams[f"stream_{stype}_sender_{sid}"] = {
                "packets_received": data.get("packets_received", 0),
                "packets_lost": data.get("packets_lost", 0),
                "jitter_ms": round(data.get("jitter", 0.0), 2),
                "transit_ms": data.get("last_transit", 0),
            }

        return {
            "active": True,
            "total_packets_received": self.udp_client.total_packets_received,
            "total_bytes_received": self.udp_client.total_bytes_received,
            "total_replayed_dropped": self.udp_client.total_replayed_dropped,
            "total_auth_failed_dropped": self.udp_client.total_auth_failed_dropped,
            "streams": streams,
        }
