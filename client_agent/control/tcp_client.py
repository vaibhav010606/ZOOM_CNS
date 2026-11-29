"""
Async TLS TCP Control Client
Handles TLS connection establishment, length-prefixed stream framing,
sending structured requests, awaiting correlated responses, and receiving broadcasts.
"""

import asyncio
import json
import logging
import ssl
from typing import Callable, Coroutine, Dict, Optional
from shared.framing import StreamAccumulator, encode_frame, FramingError
from shared.messages import (
    create_message,
    validate_message,
    MSG_PING,
    MSG_PONG,
)
from client_agent.security.tls_context import create_client_ssl_context

logger = logging.getLogger("tcp_client")


class AsyncTCPClient:
    """
    Client agent TCP control connection using TLS and length-prefixed framing.
    """

    def __init__(
        self,
        server_host: str = "127.0.0.1",
        server_port: int = 8443,
        ssl_context: Optional[ssl.SSLContext] = None,
        ca_cert_path: str = "certificates/ca.crt",
        check_hostname: bool = True,
    ):
        self.server_host = server_host
        self.server_port = server_port
        self.ssl_context = ssl_context or create_client_ssl_context(
            ca_cert_path=ca_cert_path, check_hostname=check_hostname
        )
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self._accumulator = StreamAccumulator()
        self._running = False
        self._listen_task: Optional[asyncio.Task] = None
        self._pending_requests: Dict[str, asyncio.Future] = {}
        self._on_message_callback: Optional[Callable[[dict], Coroutine]] = None

    @property
    def is_connected(self) -> bool:
        return self._running and self.writer is not None and not self.writer.is_closing()

    def set_message_handler(self, callback: Callable[[dict], Coroutine]) -> None:
        """Sets a callback for unhandled/broadcast incoming messages."""
        self._on_message_callback = callback

    async def connect(self) -> None:
        """Establishes the TLS-secured TCP connection with the server."""
        logger.info(f"[*] Connecting to {self.server_host}:{self.server_port} via TLS...")
        self.reader, self.writer = await asyncio.open_connection(
            host=self.server_host,
            port=self.server_port,
            ssl=self.ssl_context,
            server_hostname=self.server_host if self.ssl_context.check_hostname else None,
        )
        self._running = True
        self._accumulator.reset()
        self._listen_task = asyncio.create_task(self._receive_loop())
        logger.info(f"[+] TLS Connection established with {self.server_host}:{self.server_port}")

    async def _receive_loop(self) -> None:
        """Background loop reading and reassembling incoming framed stream data."""
        try:
            while self._running and self.reader:
                chunk = await self.reader.read(4096)
                if not chunk:
                    logger.info("[-] Server closed TCP connection (EOF)")
                    break

                frames = self._accumulator.feed(chunk)
                for frame in frames:
                    try:
                        msg_dict = json.loads(frame.decode("utf-8"))
                        validate_message(msg_dict)
                        self._process_incoming_message(msg_dict)
                    except json.JSONDecodeError:
                        logger.error("[!] Failed to decode incoming JSON frame")
                    except ValueError as ve:
                        logger.error(f"[!] Validation error on incoming message: {ve}")

        except asyncio.CancelledError:
            pass
        except Exception as e:
            if self._running:
                logger.error(f"[!] Error in client receive loop: {e}")
        finally:
            self._running = False

    def _process_incoming_message(self, msg: dict) -> None:
        msg_id = msg.get("message_id")
        # Check if a caller is awaiting a correlated response
        if msg_id and msg_id in self._pending_requests:
            future = self._pending_requests.pop(msg_id)
            if not future.done():
                future.set_result(msg)
                return

        # Otherwise dispatch to general message listener
        if self._on_message_callback:
            asyncio.create_task(self._on_message_callback(msg))

    async def send_message(self, message: dict) -> None:
        """Encodes and transmits a framed message."""
        if not self.is_connected or not self.writer:
            logger.info("[*] TCP client not connected; attempting automatic reconnection...")
            reconnected = await self.reconnect(max_attempts=3, base_delay=0.2)
            if not reconnected or not self.writer:
                raise ConnectionError("TCP Client is not connected to server")

        frame_bytes = encode_frame(message)
        self.writer.write(frame_bytes)
        await self.writer.drain()

    async def send_and_wait(self, message: dict, timeout: float = 5.0) -> dict:
        """Sends a request message and waits for a correlated response with matching message_id."""
        msg_id = message["message_id"]
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self._pending_requests[msg_id] = future

        try:
            await self.send_message(message)
            return await asyncio.wait_for(future, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending_requests.pop(msg_id, None)
            raise TimeoutError(f"Timed out after {timeout}s waiting for response to {msg_id}")

    async def ping(self) -> float:
        """Sends a PING message and measures Round-Trip Time (RTT) in milliseconds."""
        import time
        start_time = time.time()
        ping_msg = create_message(
            message_type=MSG_PING,
            sender_id="client",
            payload={"client_timestamp": start_time},
        )
        response = await self.send_and_wait(ping_msg, timeout=3.0)
        rtt_ms = (time.time() - start_time) * 1000.0
        return rtt_ms

    async def disconnect(self) -> None:
        """Disconnects and terminates the background receiver."""
        self._running = False
        if self._listen_task:
            self._listen_task.cancel()
            try:
                await self._listen_task
            except asyncio.CancelledError:
                pass
            self._listen_task = None

        if self.writer:
            try:
                self.writer.close()
                try:
                    await asyncio.wait_for(self.writer.wait_closed(), timeout=0.2)
                except Exception:
                    pass
            except Exception:
                pass
            self.writer = None
            self.reader = None

        self._accumulator = StreamAccumulator()

        # Cancel any hanging pending futures
        for future in self._pending_requests.values():
            if not future.done():
                future.cancel()
        self._pending_requests.clear()
        logger.info("[*] TCP Client disconnected.")

    async def close(self) -> None:
        """Alias for disconnect()."""
        await self.disconnect()

    async def reconnect(
        self,
        max_attempts: int = 5,
        base_delay: float = 0.3,
        max_delay: float = 4.0,
    ) -> bool:
        """Attempts to re-establish the TLS TCP connection with exponential backoff."""
        await self.disconnect()
        for attempt in range(1, max_attempts + 1):
            delay = min(base_delay * (2 ** (attempt - 1)), max_delay)
            logger.info(f"[*] Reconnect attempt {attempt}/{max_attempts} in {delay:.2f}s...")
            await asyncio.sleep(delay)
            try:
                await self.connect()
                logger.info(f"[+] Reconnected to server on attempt {attempt}")
                return True
            except Exception as e:
                logger.warning(f"[!] Reconnect attempt {attempt} failed: {e}")
        return False
