"""
Multi-User Browser WebSocket Gateway
Allows remote web browsers (e.g. hosted on Vercel) to join CNSAAT meetings
with zero local Python installation by spawning an isolated headless
LocalMediaAgent session per WebSocket connection on the cloud server.
"""

import argparse
import asyncio
import base64
import json
import logging
import os
import signal
import sys
from typing import Any, Dict, Optional, Set, Tuple

import websockets
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

# Ensure project root is importable when launched directly
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from client_agent.agent import LocalMediaAgent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] (%(name)s) %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("browser_gateway")


class WebSocketSessionBridge:
    """Single-connection bridge adapter with bounded, coalesced media dispatch."""

    MAX_AUDIO_BACKLOG_BYTES = 19200  # 200 ms @ 48 kHz mono int16

    def __init__(self, websocket: ServerConnection):
        self.websocket = websocket
        self._control_queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._pending_video: Dict[Tuple[int, int], bytes] = {}
        self._pending_audio: Dict[int, bytearray] = {}
        self._wakeup = asyncio.Event()
        self._writer_task: Optional[asyncio.Task] = None
        self._running = False

    async def start(self) -> None:
        self._running = True
        if self._writer_task is None or self._writer_task.done():
            self._writer_task = asyncio.create_task(self._writer_loop())

    async def stop(self) -> None:
        self._running = False
        self._wakeup.set()
        if self._writer_task:
            self._writer_task.cancel()
            try:
                await self._writer_task
            except asyncio.CancelledError:
                pass
            self._writer_task = None
        if self.websocket.state is State.OPEN:
            try:
                await self.websocket.close()
            except Exception:
                pass

    async def _send_json(self, payload: Dict[str, Any]) -> None:
        if self.websocket.state is not State.OPEN:
            return
        try:
            await self.websocket.send(json.dumps(payload))
        except ConnectionClosed:
            pass

    async def _writer_loop(self) -> None:
        """Flushes control events first, then coalesced audio and latest video frames."""
        try:
            while self._running and self.websocket.state is State.OPEN:
                await self._wakeup.wait()
                self._wakeup.clear()

                while not self._control_queue.empty():
                    payload = self._control_queue.get_nowait()
                    await self._send_json(payload)

                if self._pending_audio:
                    audio_batch = self._pending_audio
                    self._pending_audio = {}
                    for sender_id, pcm_buf in audio_batch.items():
                        if not pcm_buf:
                            continue
                        b64 = base64.b64encode(bytes(pcm_buf)).decode("ascii")
                        await self._send_json({
                            "type": "remote_audio_frame",
                            "sender_id": sender_id,
                            "sample_rate": 48000,
                            "audio_data": b64,
                        })

                if self._pending_video:
                    video_batch = self._pending_video
                    self._pending_video = {}
                    for (sender_id, stream_type), jpeg_bytes in video_batch.items():
                        if not jpeg_bytes:
                            continue
                        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
                        await self._send_json({
                            "type": "remote_video_frame",
                            "sender_id": sender_id,
                            "stream_type": stream_type,
                            "frame_data": f"data:image/jpeg;base64,{b64}",
                        })
        except asyncio.CancelledError:
            pass

    async def send_local_frame(self, jpeg_bytes: bytes) -> None:
        if not jpeg_bytes:
            return
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        await self._send_json({
            "type": "local_video_frame",
            "frame_data": f"data:image/jpeg;base64,{b64}",
        })

    async def send_remote_frame(self, sender_id: int, stream_type: int, jpeg_bytes: bytes) -> None:
        if not jpeg_bytes or not self._running:
            return
        self._pending_video[(sender_id, stream_type)] = jpeg_bytes
        self._wakeup.set()

    async def send_remote_audio(self, sender_id: int, pcm_bytes: bytes, sample_rate: int = 48000) -> None:
        if not pcm_bytes or not self._running:
            return
        buf = self._pending_audio.setdefault(sender_id, bytearray())
        buf.extend(pcm_bytes)
        if len(buf) > self.MAX_AUDIO_BACKLOG_BYTES:
            del buf[:len(buf) - self.MAX_AUDIO_BACKLOG_BYTES]
        self._wakeup.set()

    async def send_event(self, event_type: str, data: Dict[str, Any]) -> None:
        payload = {"type": event_type, **data}
        if not self._running:
            await self._send_json(payload)
            return
        if self._control_queue.full():
            try:
                self._control_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._control_queue.put_nowait(payload)
            self._wakeup.set()
        except asyncio.QueueFull:
            pass


class BrowserGatewayServer:
    """Hosts a WebSocket endpoint that maps each browser tab to an isolated CNSAAT session."""

    def __init__(
        self,
        ws_host: str = "127.0.0.1",
        ws_port: int = 8765,
        tcp_host: str = "127.0.0.1",
        tcp_port: int = 8443,
        udp_host: str = "127.0.0.1",
        udp_port: int = 9000,
        ca_cert_path: Optional[str] = "certificates/ca.crt",
        gateway_token: Optional[str] = None,
        check_hostname: Optional[bool] = None,
    ):
        self.ws_host = ws_host
        self.ws_port = ws_port
        self.tcp_host = tcp_host
        self.tcp_port = tcp_port
        self.udp_host = udp_host
        self.udp_port = udp_port
        self.ca_cert_path = ca_cert_path
        self.gateway_token = gateway_token
        self.check_hostname = check_hostname
        self._server = None
        self._active_agents: Set[LocalMediaAgent] = set()

    @property
    def port(self) -> int:
        if self._server and self._server.sockets:
            return self._server.sockets[0].getsockname()[1]
        return self.ws_port

    async def start(self) -> None:
        self._server = await serve(
            self._handle_client,
            self.ws_host,
            self.ws_port,
            max_size=10 * 1024 * 1024,
            ping_interval=30,
            ping_timeout=120,
        )
        logger.info(
            f"[+] Browser Gateway listening on ws://{self.ws_host}:{self.port} "
            f"(upstream {self.tcp_host}:{self.tcp_port} / UDP {self.udp_port})"
        )

    async def stop(self) -> None:
        for agent in list(self._active_agents):
            try:
                await agent.stop()
            except Exception:
                pass
        self._active_agents.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        logger.info("[*] Browser Gateway stopped.")

    async def _authenticate(self, websocket: ServerConnection) -> bool:
        try:
            raw_msg = await asyncio.wait_for(websocket.recv(), timeout=15.0)
            msg = json.loads(raw_msg)
        except Exception:
            await websocket.close(1008, "Authentication handshake required")
            return False

        if msg.get("action") != "auth":
            await websocket.send(json.dumps({
                "type": "auth_required",
                "message": "Send {'action': 'auth', 'token': '...'} first.",
            }))
            await websocket.close(1008, "Authentication required")
            return False

        if self.gateway_token and msg.get("token") != self.gateway_token:
            await websocket.send(json.dumps({
                "type": "auth_error",
                "message": "Invalid gateway token.",
            }))
            await websocket.close(1008, "Invalid token")
            return False

        await websocket.send(json.dumps({
            "type": "auth_ok",
            "message": "Authenticated with cloud media gateway.",
            "mode": "browser_gateway",
        }))
        return True

    async def _handle_client(self, websocket: ServerConnection) -> None:
        if not await self._authenticate(websocket):
            return

        adapter = WebSocketSessionBridge(websocket)
        agent = LocalMediaAgent(
            tcp_host=self.tcp_host,
            tcp_port=self.tcp_port,
            ca_cert_path=self.ca_cert_path,
            udp_relay_host=self.udp_host,
            udp_relay_port=self.udp_port,
            check_hostname=self.check_hostname,
            headless=True,
            bridge=adapter,
        )
        self._active_agents.add(agent)
        logger.info(f"[+] Gateway session started for {websocket.remote_address}")

        close_info = ""
        try:
            await agent.start()
            async for raw_msg in websocket:
                try:
                    msg = json.loads(raw_msg)
                except Exception as exc:
                    await adapter._send_json({"type": "error", "message": f"Malformed JSON: {exc}"})
                    continue

                action = msg.get("action")
                if not action:
                    continue

                if action == "gateway_ping":
                    await adapter._send_json({"type": "gateway_pong"})
                    continue

                if not agent.tcp_client.is_connected and action in ("login", "register"):
                    try:
                        await agent.tcp_client.connect()
                    except Exception as exc:
                        await agent._send_browser_error(websocket, action, f"Central server unavailable: {exc}")
                        continue

                try:
                    await agent._handle_browser_action(action, msg, websocket)
                except Exception as exc:
                    logger.error(f"[!] Gateway action error '{action}': {exc}")
                    await adapter._send_json({
                        "type": "action_response",
                        "action": action,
                        "success": False,
                        "data": {"status": "ERROR", "message": str(exc)},
                    })
        except ConnectionClosed as exc:
            close_info = f" (code={exc.code}, reason={exc.reason})"
        except Exception as exc:
            logger.exception(f"[!] Unexpected gateway session error: {exc}")
        finally:
            self._active_agents.discard(agent)
            await agent.stop()
            logger.info(f"[-] Gateway session closed for {websocket.remote_address}{close_info}")


def parse_args():
    parser = argparse.ArgumentParser(description="CNSAAT Multi-User Browser WebSocket Gateway")
    parser.add_argument("--ws-host", default="127.0.0.1", help="WebSocket bind host (default: 127.0.0.1)")
    parser.add_argument("--ws-port", type=int, default=8765, help="WebSocket bind port (default: 8765)")
    parser.add_argument("--tcp-host", default="127.0.0.1", help="Upstream central TCP host")
    parser.add_argument("--tcp-port", type=int, default=8443, help="Upstream central TCP port")
    parser.add_argument("--udp-host", default="127.0.0.1", help="Upstream central UDP host")
    parser.add_argument("--udp-port", type=int, default=9000, help="Upstream central UDP port")
    parser.add_argument("--ca-cert", default="certificates/ca.crt", help="Central server CA cert path")
    parser.add_argument("--gateway-token", default=None, help="Optional shared token for WebSocket clients")
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    gateway = BrowserGatewayServer(
        ws_host=args.ws_host,
        ws_port=args.ws_port,
        tcp_host=args.tcp_host,
        tcp_port=args.tcp_port,
        udp_host=args.udp_host,
        udp_port=args.udp_port,
        ca_cert_path=args.ca_cert,
        gateway_token=args.gateway_token,
    )
    await gateway.start()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    try:
        await stop_event.wait()
    except (asyncio.CancelledError, KeyboardInterrupt):
        pass
    finally:
        await gateway.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
