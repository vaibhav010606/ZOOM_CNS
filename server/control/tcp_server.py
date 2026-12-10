"""
Async TLS TCP Control Server
Manages TLS-secured client sessions, length-prefixed stream framing,
message routing, and broadcast delivery across concurrent clients.
"""

import asyncio
import json
import logging
import ssl
import time
from typing import Callable, Coroutine, Dict, Optional, Set, List
from shared.framing import StreamAccumulator, encode_frame, FramingError
from shared.messages import (
    create_message,
    validate_message,
    MSG_PING,
    MSG_PONG,
    MSG_ERROR,
)
from server.security.tls_context import create_server_ssl_context

logger = logging.getLogger("tcp_server")


class ClientSession:
    """Represents an active connected client over TLS."""

    def __init__(
        self,
        session_id: str,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        client_address: tuple,
    ):
        self.session_id = session_id
        self.reader = reader
        self.writer = writer
        self.client_address = client_address
        self.user_id: Optional[str] = None
        self.room_id: Optional[str] = None
        self.pending_room_id: Optional[str] = None
        self.accumulator = StreamAccumulator()
        self.authenticated = False
        self.is_active = True
        self.msg_timestamps: List[float] = []
        self.rate_limit_max_msgs: int = 50
        self.rate_limit_window_s: float = 1.0

    async def send_message(self, message: dict) -> None:
        """Encodes and writes a framed message to this client's TLS socket."""
        if not self.is_active or self.writer.is_closing():
            return
        frame_bytes = encode_frame(message)
        self.writer.write(frame_bytes)
        await self.writer.drain()

    async def close(self) -> None:
        """Closes the client connection gracefully."""
        self.is_active = False
        try:
            self.writer.close()
            try:
                await asyncio.wait_for(self.writer.wait_closed(), timeout=0.2)
            except Exception:
                pass
        except Exception:
            pass


class AsyncTCPServer:
    """
    Central TCP control server running over TLS.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8443,
        ssl_context: Optional[ssl.SSLContext] = None,
        cert_path: str = "certificates/server.crt",
        key_path: str = "certificates/server.key",
    ):
        self.host = host
        self.port = port
        self.ssl_context = ssl_context or create_server_ssl_context(cert_path, key_path)
        self._server: Optional[asyncio.Server] = None
        self.sessions: Dict[str, ClientSession] = {}
        self._message_handlers: Dict[str, Callable[[ClientSession, dict], Coroutine]] = {}
        self._on_disconnect_callback: Optional[Callable[[ClientSession], Coroutine]] = None
        self._register_default_handlers()

    def _register_default_handlers(self) -> None:
        self.register_handler(MSG_PING, self._handle_ping)

    def register_handler(
        self, message_type: str, handler: Callable[[ClientSession, dict], Coroutine]
    ) -> None:
        """Registers an asynchronous handler for a specific control message_type."""
        self._message_handlers[message_type] = handler

    def set_disconnect_handler(
        self, callback: Callable[[ClientSession], Coroutine]
    ) -> None:
        """Registers an asynchronous callback invoked when a client session disconnects."""
        self._on_disconnect_callback = callback

    async def _handle_ping(self, session: ClientSession, msg: dict) -> None:
        """Responds to client keep-alive pings."""
        pong = create_message(
            message_type=MSG_PONG,
            sender_id="server",
            room_id=session.room_id,
            payload={"client_timestamp": msg["payload"].get("client_timestamp")},
            message_id=msg["message_id"],
        )
        await session.send_message(pong)

    async def _handle_client_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer_addr = writer.get_extra_info("peername")
        session_id = f"{peer_addr[0]}:{peer_addr[1]}"
        session = ClientSession(session_id, reader, writer, peer_addr)
        self.sessions[session_id] = session

        logger.info(f"[+] Client connected via TLS from {peer_addr} (Session: {session_id})")

        try:
            while session.is_active:
                chunk = await reader.read(4096)
                if not chunk:
                    # EOF: Client closed socket
                    logger.info(f"[-] Client {session_id} disconnected (EOF)")
                    break

                try:
                    raw_frames = session.accumulator.feed(chunk)
                except FramingError as fe:
                    logger.error(f"[!] Framing error from {session_id}: {fe}")
                    err_msg = create_message(
                        message_type=MSG_ERROR,
                        sender_id="server",
                        payload={"error": "FRAMING_ERROR", "details": str(fe)},
                    )
                    await session.send_message(err_msg)
                    break

                for raw_frame in raw_frames:
                    try:
                        msg_dict = json.loads(raw_frame.decode("utf-8"))
                        validate_message(msg_dict)
                        await self._dispatch_message(session, msg_dict)
                    except json.JSONDecodeError:
                        logger.warning(f"[!] Invalid JSON payload from {session_id}")
                    except ValueError as ve:
                        logger.warning(f"[!] Malformed message from {session_id}: {ve}")

        except (asyncio.IncompleteReadError, ConnectionResetError):
            logger.info(f"[-] Client connection reset: {session_id}")
        except Exception as e:
            logger.error(f"[!] Unexpected error in client handler {session_id}: {e}", exc_info=True)
        finally:
            await self._cleanup_session(session)

    async def _dispatch_message(self, session: ClientSession, msg: dict) -> None:
        now = time.time()
        # Clean timestamps older than rate_limit_window_s
        session.msg_timestamps = [t for t in session.msg_timestamps if now - t < session.rate_limit_window_s]
        session.msg_timestamps.append(now)

        if len(session.msg_timestamps) > session.rate_limit_max_msgs:
            logger.warning(f"[!] Rate limit exceeded for session {session.session_id}")
            err_msg = create_message(
                message_type=MSG_ERROR,
                sender_id="server",
                payload={"error": "RATE_LIMIT_EXCEEDED", "limit": session.rate_limit_max_msgs},
                message_id=msg.get("message_id"),
            )
            await session.send_message(err_msg)
            return

        msg_type = msg["message_type"]
        handler = self._message_handlers.get(msg_type)
        if handler:
            try:
                await handler(session, msg)
            except Exception as e:
                logger.error(f"[!] Error in message handler for '{msg_type}': {e}", exc_info=True)
                err_msg = create_message(
                    message_type=MSG_ERROR,
                    sender_id="server",
                    payload={"error": "INTERNAL_SERVER_ERROR", "details": str(e)},
                    message_id=msg.get("message_id"),
                )
                await session.send_message(err_msg)
        else:
            logger.warning(f"[?] No handler registered for message_type: '{msg_type}'")
            err_msg = create_message(
                message_type=MSG_ERROR,
                sender_id="server",
                payload={"error": "UNRECOGNIZED_MESSAGE_TYPE", "type": msg_type},
                message_id=msg["message_id"],
            )
            await session.send_message(err_msg)

    async def broadcast_to_room(
        self, room_id: str, message: dict, exclude_session_id: Optional[str] = None
    ) -> None:
        """Broadcasts a framed message to all connected clients in a specific room."""
        targets = [
            s for s in self.sessions.values()
            if s.room_id == room_id and s.session_id != exclude_session_id and s.is_active
        ]
        if targets:
            await asyncio.gather(
                *(s.send_message(message) for s in targets),
                return_exceptions=True,
            )

    async def _cleanup_session(self, session: ClientSession) -> None:
        self.sessions.pop(session.session_id, None)
        if self._on_disconnect_callback:
            try:
                await self._on_disconnect_callback(session)
            except Exception as e:
                logger.debug(f"[!] Disconnect cleanup callback error for {session.session_id}: {e}")
        await session.close()
        logger.info(f"[*] Cleaned up session: {session.session_id} (Active: {len(self.sessions)})")

    async def start(self) -> None:
        """Binds and starts the TLS TCP server."""
        self._server = await asyncio.start_server(
            self._handle_client_connection,
            host=self.host,
            port=self.port,
            ssl=self.ssl_context,
            reuse_address=True,
        )
        logger.info(f"[+] Async TLS TCP Server listening on {self.host}:{self.port}")

    async def stop(self) -> None:
        """Stops the server and terminates all active sessions."""
        if self._server:
            self._server.close()

        sessions = list(self.sessions.values())
        for session in sessions:
            await session.close()
        self.sessions.clear()

        if self._server:
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=0.5)
            except Exception:
                pass
            self._server = None
        logger.info("[*] TCP Server stopped gracefully.")
