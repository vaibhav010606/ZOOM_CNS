"""
Asynchronous UDP Media Client
Manages client-side UDP datagram transmission, sequence number generation,
NAT keepalives, sequence-gap loss tracking, interarrival jitter estimation,
and video frame fragmentation/reassembly via the video pipeline.
"""

import asyncio
import logging
import math
import time
from typing import Any, Callable, Dict, Optional, Tuple
from shared.constants import (
    PACKET_TYPE_MEDIA,
    PACKET_TYPE_REGISTER,
    PACKET_TYPE_HEARTBEAT,
    PACKET_TYPE_ACK,
    STREAM_TYPE_CONTROL,
    STREAM_TYPE_VIDEO,
    STREAM_TYPE_SCREEN,
    UDP_HEADER_FORMAT,
    UDP_HEADER_SIZE,
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
)
from shared.protocol import pack_packet, unpack_packet, PacketValidationError
from shared.udp_transport import configure_udp_transport, recover_udp_transport
from client_agent.security.replay_window import ReplayWindow
from client_agent.security.crypto_engine import CryptoSecurityError
from client_agent.media.video_fragmenter import fragment_frame
from client_agent.media.frame_assembler import FrameAssembler

logger = logging.getLogger("udp_client")


class UDPClientProtocol(asyncio.DatagramProtocol):
    """Handles incoming raw datagrams and passes them to client handlers."""

    def __init__(self, on_packet_callback: Callable[[dict, bytes], None]):
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.on_packet_callback = on_packet_callback

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport
        configure_udp_transport(transport)

    def error_received(self, exc: Exception) -> None:
        recover_udp_transport(self.transport, exc)

    def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
        try:
            header, payload = unpack_packet(data)
            self.on_packet_callback(header, payload)
        except PacketValidationError as e:
            logger.debug(f"[!] Client dropped malformed packet: {e}")


class AsyncUDPClient:
    """
    Client UDP networking component.
    """

    def __init__(
        self,
        relay_host: str = "127.0.0.1",
        relay_port: int = 9000,
        room_id: int = 0,
        sender_id: int = 0,
        crypto_engine: Optional[Any] = None,
    ):
        self.relay_host = relay_host
        self.relay_port = relay_port
        self.room_id = room_id
        self.sender_id = sender_id
        self.crypto_engine = crypto_engine

        self.transport: Optional[asyncio.DatagramTransport] = None
        self.protocol: Optional[UDPClientProtocol] = None

        # Sequence counters per stream type
        self._sequence_counters: Dict[int, int] = {}

        # Anti-Replay Windows per (stream_type, sender_id)
        self._replay_windows: Dict[Tuple[int, int], Any] = {}

        # Inbound Statistics per (stream_type, sender_id)
        self.stats: Dict[Tuple[int, int], dict] = {}
        self.total_packets_received = 0
        self.total_bytes_received = 0
        self.total_replayed_dropped = 0
        self.total_auth_failed_dropped = 0

        # Listener callbacks: stream_type -> callback(header, payload)
        self._stream_listeners: Dict[int, Callable[[dict, bytes], None]] = {}

        self._heartbeat_task: Optional[asyncio.Task] = None
        self._registration_event = asyncio.Event()

        # Video frame reassemblers: stream_type -> FrameAssembler
        # (one assembler per stream type so VIDEO and SCREEN are independent)
        self._frame_assemblers: Dict[int, FrameAssembler] = {}

        # Monotonic frame ID counter for video sending
        self._frame_id_counter: int = 0
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    async def start(self) -> None:
        """Binds client UDP socket to an ephemeral local port."""
        self._loop = asyncio.get_running_loop()
        self.transport, self.protocol = await self._loop.create_datagram_endpoint(
            lambda: UDPClientProtocol(self._on_datagram_received),
            local_addr=("0.0.0.0", 0),
        )
        local_port = self.transport.get_extra_info("sockname")[1]
        logger.info(f"[+] UDP Client bound to local port {local_port}")

    def _do_sendto(self, data: bytes, target_addr: Tuple[str, int]) -> None:
        """Direct datagram transmission safely executed on event loop thread."""
        if self.transport and not self.transport.is_closing():
            try:
                self.transport.sendto(data, target_addr)
            except Exception as e:
                logger.debug(f"[!] UDP sendto error: {e}")

    def _safe_sendto(self, data: bytes, target_addr: Tuple[str, int]) -> None:
        """Thread-safe datagram transmission on asyncio DatagramTransport."""
        if not self.transport or self.transport.is_closing():
            return
        if self._loop and not self._loop.is_closed():
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None

            if running_loop is self._loop:
                self._do_sendto(data, target_addr)
            else:
                self._loop.call_soon_threadsafe(self._do_sendto, data, target_addr)
        else:
            self._do_sendto(data, target_addr)

    def register_stream_listener(
        self, stream_type: int, callback: Callable[[dict, bytes], None]
    ) -> None:
        self._stream_listeners[stream_type] = callback

    def _next_sequence_number(self, stream_type: int) -> int:
        seq = self._sequence_counters.get(stream_type, 0)
        self._sequence_counters[stream_type] = (seq + 1) & 0xFFFFFFFF
        return seq

    async def register_with_relay(self, timeout: float = 3.0) -> bool:
        """Sends registration datagrams with retry to the relay and awaits ACK."""
        self._registration_event.clear()
        reg_pkt = pack_packet(
            packet_type=PACKET_TYPE_REGISTER,
            stream_type=STREAM_TYPE_CONTROL,
            room_id=self.room_id,
            sender_id=self.sender_id,
            sequence_number=0,
            frame_id=0,
            payload=b"REGISTER",
        )
        
        # Send immediately and retry every 400ms until timeout or ACK received
        start_time = time.monotonic()
        while time.monotonic() - start_time < timeout:
            self._safe_sendto(reg_pkt, (self.relay_host, self.relay_port))
            try:
                await asyncio.wait_for(self._registration_event.wait(), timeout=0.4)
                logger.info(f"[+] Successfully registered with UDP Relay {self.relay_host}:{self.relay_port}")
                self._start_heartbeat()
                return True
            except asyncio.TimeoutError:
                continue

        logger.warning("[!] Timed out waiting for UDP registration ACK from relay (continuing with best-effort media transmission)")
        self._start_heartbeat()
        return False

    def _start_heartbeat(self) -> None:
        if self._heartbeat_task is None or self._heartbeat_task.done():
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def _heartbeat_loop(self) -> None:
        """Periodically transmits a lightweight keepalive datagram to keep NAT pinhole open."""
        try:
            while self.transport and not self.transport.is_closing():
                await asyncio.sleep(5.0)  # 5-second interval
                hb_pkt = pack_packet(
                    packet_type=PACKET_TYPE_HEARTBEAT,
                    stream_type=STREAM_TYPE_CONTROL,
                    room_id=self.room_id,
                    sender_id=self.sender_id,
                    sequence_number=0,
                    frame_id=0,
                )
                self._safe_sendto(hb_pkt, (self.relay_host, self.relay_port))
        except asyncio.CancelledError:
            pass

    def send_media(
        self,
        stream_type: int,
        payload: bytes,
        frame_id: int = 0,
        fragment_index: int = 0,
        total_fragments: int = 1,
        nonce: bytes = b"\x00" * 12,
    ) -> None:
        """Packs and immediately transmits an application-layer media datagram."""
        if not self.transport or self.transport.is_closing():
            raise ConnectionError("UDP Client transport is closed")

        seq = self._next_sequence_number(stream_type)
        ts = int((time.time() * 1000) % 0xFFFFFFFF)

        final_payload = payload
        final_nonce = nonce

        if self.crypto_engine and self.crypto_engine._aesgcm:
            # Deterministic nonce generation
            final_nonce = self.crypto_engine._generate_nonce()
            import struct
            header_aad = struct.pack(
                UDP_HEADER_FORMAT,
                UDP_MAGIC_BYTE,
                PROTOCOL_VERSION,
                PACKET_TYPE_MEDIA,
                stream_type,
                self.room_id,
                self.sender_id,
                seq,
                ts,
                frame_id,
                fragment_index,
                total_fragments,
                final_nonce,
            )
            final_payload = self.crypto_engine._aesgcm.encrypt(final_nonce, payload, header_aad)

        packet = pack_packet(
            packet_type=PACKET_TYPE_MEDIA,
            stream_type=stream_type,
            room_id=self.room_id,
            sender_id=self.sender_id,
            sequence_number=seq,
            timestamp_ms=ts,
            frame_id=frame_id,
            fragment_index=fragment_index,
            total_fragments=total_fragments,
            nonce=final_nonce,
            payload=final_payload,
        )
        self._safe_sendto(packet, (self.relay_host, self.relay_port))

    def _on_datagram_received(self, header: dict, payload: bytes) -> None:
        pkt_type = header["packet_type"]

        if pkt_type == PACKET_TYPE_ACK:
            self._registration_event.set()
            return

        stream_key = (header["stream_type"], header["sender_id"])
        seq = header["sequence_number"]

        # Anti-Replay Protection Check (RFC 6479): reject duplicates/stale packets before AEAD,
        # and only advance the window after AEAD tag verification succeeds.
        if stream_key not in self._replay_windows:
            self._replay_windows[stream_key] = ReplayWindow()

        replay_win = self._replay_windows[stream_key]
        if not replay_win.is_valid(seq):
            self.total_replayed_dropped += 1
            logger.warning(f"[!] Dropped replayed/stale packet from Sender {header['sender_id']} Seq {seq}")
            return

        final_payload = payload

        # AES-256-GCM Decryption & Header AAD Verification
        if self.crypto_engine and pkt_type == PACKET_TYPE_MEDIA:
            import struct
            header_aad = struct.pack(
                UDP_HEADER_FORMAT,
                header["magic"],
                header["version"],
                header["packet_type"],
                header["stream_type"],
                header["room_id"],
                header["sender_id"],
                header["sequence_number"],
                header["timestamp_ms"],
                header["frame_id"],
                header["fragment_index"],
                header["total_fragments"],
                header["nonce"],
            )
            try:
                final_payload = self.crypto_engine.decrypt_payload(header["nonce"], payload, header_aad)
            except CryptoSecurityError as e:
                self.total_auth_failed_dropped += 1
                logger.error(f"[!] Authentication tag failure from Sender {header['sender_id']}: {e}")
                return

        if not replay_win.check_and_update(seq):
            self.total_replayed_dropped += 1
            logger.warning(f"[!] Dropped replayed/stale packet from Sender {header['sender_id']} Seq {seq}")
            return

        self.total_packets_received += 1
        self.total_bytes_received += len(final_payload)

        # Update per-stream statistical metrics (RFC 3550 Jitter & Loss)
        self._update_metrics(stream_key, header)

        # Dispatch to registered application listener
        listener = self._stream_listeners.get(header["stream_type"])
        if listener:
            listener(header, final_payload)

    def _update_metrics(self, stream_key: Tuple[int, int], header: dict) -> None:
        now_ms = int((time.time() * 1000) % 0xFFFFFFFF)
        seq = header["sequence_number"]
        pkt_ts = header["timestamp_ms"]

        if stream_key not in self.stats:
            self.stats[stream_key] = {
                "last_seq": seq,
                "packets_received": 1,
                "packets_lost": 0,
                "last_transit": now_ms - pkt_ts,
                "jitter": 0.0,
            }
            return

        stat = self.stats[stream_key]
        stat["packets_received"] += 1

        # 1. Packet Loss Tracking via Sequence Gap
        expected_seq = (stat["last_seq"] + 1) & 0xFFFFFFFF
        if seq > expected_seq:
            stat["packets_lost"] += (seq - expected_seq)
        stat["last_seq"] = seq

        # 2. Interarrival Jitter Estimation (RFC 3550 formula):
        # D(i, j) = (R_j - S_j) - (R_i - S_i)
        # J_i = J_{i-1} + (|D(i, j)| - J_{i-1}) / 16
        current_transit = now_ms - pkt_ts
        diff = abs(current_transit - stat["last_transit"])
        stat["last_transit"] = current_transit
        stat["jitter"] += (diff - stat["jitter"]) / 16.0


    def send_video_frame(
        self,
        jpeg_bytes: bytes,
        stream_type: int = STREAM_TYPE_VIDEO,
    ) -> int:
        """
        Fragment a JPEG frame and transmit each fragment as a separate UDP datagram.

        Application-layer fragmentation splits a large JPEG into chunks of at most
        MAX_MEDIA_PAYLOAD_SIZE (1144 bytes) so each fits in a single UDP datagram
        without IP-layer fragmentation.  Every fragment carries the same frame_id but
        a unique fragment_index, allowing the receiver to reassemble.

        Each fragment is independently AES-256-GCM encrypted with its own nonce,
        so there is no cryptographic coupling between fragments.

        Parameters
        ----------
        jpeg_bytes : raw JPEG from cv2.imencode or VideoCapture callback
        stream_type : STREAM_TYPE_VIDEO (0x02) or STREAM_TYPE_SCREEN (0x03)

        Returns
        -------
        int : number of fragments sent
        """
        if not jpeg_bytes:
            return 0

        self._frame_id_counter = (self._frame_id_counter + 1) & 0xFFFFFFFF
        frame_id = self._frame_id_counter

        fragments = fragment_frame(jpeg_bytes, frame_id=frame_id, stream_type=stream_type)

        for frag in fragments:
            self.send_media(
                stream_type=frag.stream_type,
                payload=frag.payload,
                frame_id=frag.frame_id,
                fragment_index=frag.fragment_index,
                total_fragments=frag.total_fragments,
            )

        return len(fragments)

    def get_frame_assembler(self, stream_type: int) -> FrameAssembler:
        """Return (creating if needed) the FrameAssembler for *stream_type*."""
        if stream_type not in self._frame_assemblers:
            self._frame_assemblers[stream_type] = FrameAssembler()
        return self._frame_assemblers[stream_type]

    def close(self) -> None:
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None
        if self.transport:
            self.transport.close()
            self.transport = None
            logger.info("[*] UDP Client closed.")
