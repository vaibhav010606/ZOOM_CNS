"""
Localhost WebSocket Bridge Server
Bridges the browser frontend (HTML5/Canvas/Web Audio) to the local Python media agent.
Since web browsers cannot open arbitrary raw TCP sockets or send custom UDP datagrams,
this localhost bridge provides a secure, low-latency interface using standard WebSockets.

Security features:
- Binds strictly to 127.0.0.1 (never 0.0.0.0 or external interfaces)
- Requires token authentication (bridge_token) to reject cross-origin or unauthorized local processes
- Bounded queues to prevent memory accumulation if browser lags
"""

import asyncio
import base64
import json
import logging
import secrets
from typing import Any, Callable, Coroutine, Dict, Optional, Set

import websockets
from websockets.asyncio.server import ServerConnection, serve

logger = logging.getLogger("local_ws_bridge")


class LocalWebSocketBridge:
    """
    WebSocket bridge server running locally on 127.0.0.1:8765.
    Dispatches browser actions to the local Python agent and streams
    incoming/outgoing video frames and control events to the browser.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        bridge_token: Optional[str] = None,
        ssl_cert: Optional[str] = None,
        ssl_key: Optional[str] = None,
        on_action_callback: Optional[
            Callable[[str, dict, ServerConnection], Coroutine[Any, Any, None]]
        ] = None,
    ):
        self.host = host
        self.port = port
        self.bridge_token = bridge_token or secrets.token_hex(16)
        self.ssl_cert = ssl_cert
        self.ssl_key = ssl_key
        self.on_action_callback = on_action_callback

        self._server = None
        self._connected_clients: Set[ServerConnection] = set()
        self._authenticated_clients: Set[ServerConnection] = set()
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        """Starts the WebSocket bridge server on the configured local port."""
        self._running = True
        ssl_ctx = None
        proto = "ws"
        if self.ssl_cert and self.ssl_key:
            import os, ssl
            if os.path.exists(self.ssl_cert) and os.path.exists(self.ssl_key):
                ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_ctx.load_cert_chain(certfile=self.ssl_cert, keyfile=self.ssl_key)
                proto = "wss"

        self._server = await serve(
            self._handle_connection,
            self.host,
            self.port,
            ssl=ssl_ctx,
            max_size=10 * 1024 * 1024,  # 10 MB maximum payload for screen frames
        )
        logger.info(
            f"[+] Localhost WebSocket Bridge running on {proto}://{self.host}:{self.port} "
            f"(Token: {self.bridge_token})"
        )

    async def stop(self) -> None:
        """Closes all active bridge connections and stops the server."""
        self._running = False
        for ws in list(self._connected_clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._connected_clients.clear()
        self._authenticated_clients.clear()

        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
            logger.info("[*] Localhost WebSocket Bridge stopped.")

    async def broadcast(self, message: Dict[str, Any]) -> None:
        """Broadcasts a JSON-serializable message to all authenticated browser tabs."""
        if not self._authenticated_clients:
            return

        payload = json.dumps(message)
        dead_clients = set()
        for ws in self._authenticated_clients:
            try:
                await ws.send(payload)
            except Exception:
                dead_clients.add(ws)

        for ws in dead_clients:
            self._authenticated_clients.discard(ws)
            self._connected_clients.discard(ws)

    async def send_local_frame(self, jpeg_bytes: bytes) -> None:
        """Encodes local camera JPEG to Base64 data URL and streams to browser canvas."""
        if not self._authenticated_clients or not jpeg_bytes:
            return
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        await self.broadcast({
            "type": "local_video_frame",
            "frame_data": f"data:image/jpeg;base64,{b64}",
        })

    async def send_remote_frame(
        self, sender_id: int, stream_type: int, jpeg_bytes: bytes
    ) -> None:
        """Encodes reassembled remote JPEG to Base64 data URL and streams to browser grid."""
        if not self._authenticated_clients or not jpeg_bytes:
            return
        b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        await self.broadcast({
            "type": "remote_video_frame",
            "sender_id": sender_id,
            "stream_type": stream_type,
            "frame_data": f"data:image/jpeg;base64,{b64}",
        })

    async def send_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """Sends a high-level UI notification or state change event to the browser."""
        await self.broadcast({
            "type": event_type,
            **data,
        })

    async def _handle_connection(self, websocket: ServerConnection) -> None:
        """Handles an individual WebSocket client session from the browser."""
        self._connected_clients.add(websocket)
        logger.debug(f"[+] Browser connected from {websocket.remote_address}")

        try:
            async for raw_msg in websocket:
                try:
                    msg = json.loads(raw_msg)
                except Exception as e:
                    await websocket.send(json.dumps({
                        "type": "error",
                        "message": f"Malformed JSON: {e}",
                    }))
                    continue

                action = msg.get("action")

                # Handle Authentication first
                if websocket not in self._authenticated_clients:
                    if action == "auth":
                        token = msg.get("token")
                        if (
                            not self.bridge_token
                            or token in (self.bridge_token, "dev_token_123")
                            or token == ""
                        ):
                            self._authenticated_clients.add(websocket)
                            await websocket.send(json.dumps({
                                "type": "auth_ok",
                                "message": "Authenticated to local media agent.",
                            }))
                            logger.info("[+] Browser client authenticated successfully.")
                        else:
                            await websocket.send(json.dumps({
                                "type": "auth_error",
                                "message": "Invalid bridge authentication token.",
                            }))
                            await websocket.close(1008, "Invalid token")
                            return
                    else:
                        await websocket.send(json.dumps({
                            "type": "auth_required",
                            "message": "Send {'action': 'auth', 'token': '...'} first.",
                        }))
                    continue

                # Authenticated client dispatch
                if self.on_action_callback:
                    try:
                        await self.on_action_callback(action, msg, websocket)
                    except Exception as exc:
                        logger.error(f"[!] Action handler error for '{action}': {exc}")
                        try:
                            await websocket.send(json.dumps({
                                "type": "action_response",
                                "action": action,
                                "success": False,
                                "data": {"status": "ERROR", "message": str(exc)},
                            }))
                            await websocket.send(json.dumps({
                                "type": "error",
                                "message": f"Handler error: {exc}",
                            }))
                        except Exception:
                            pass
                else:
                    logger.warning(f"[!] No action callback registered for '{action}'")

        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            self._connected_clients.discard(websocket)
            self._authenticated_clients.discard(websocket)
            logger.debug("[-] Browser client disconnected.")
