"""
Asynchronous UDP Media Relay Server
High-performance, non-blocking UDP relay for real-time audio and video.
Tracks dynamic NAT mappings (reflexive endpoints), inspects the 44-byte unencrypted
header for routing metadata, and forwards datagrams to other room members with zero decryption.
"""

import asyncio
import logging
import time
from typing import Dict, Optional, Set, Tuple
from shared.constants import (
    UDP_HEADER_SIZE,
    PACKET_TYPE_MEDIA,
    PACKET_TYPE_REGISTER,
    PACKET_TYPE_HEARTBEAT,
    PACKET_TYPE_ACK,
    STREAM_TYPE_CONTROL,
)
from shared.protocol import unpack_packet, pack_packet, PacketValidationError
from shared.udp_transport import configure_udp_transport, recover_udp_transport

logger = logging.getLogger("udp_relay")


class UDPRelayProtocol(asyncio.DatagramProtocol):
    """
    AsyncIO Datagram Protocol implementation for the Media Relay.
    """

    def __init__(self, endpoint_timeout: float = 30.0):
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.endpoint_timeout = endpoint_timeout

        # NAT Mapping Table: (room_id, sender_id) -> (remote_addr, last_seen)
        self.endpoints: Dict[Tuple[int, int], Tuple[Tuple[str, int], float]] = {}

        # Room member reverse index: room_id -> Set[sender_id]
        self.room_members: Dict[int, Set[int]] = {}

        # Metrics
        self.total_packets_relayed = 0
        self.total_bytes_relayed = 0

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:
        self.transport = transport
        configure_udp_transport(transport)
        logger.info("[+] UDP Media Relay listening and transport bound.")

    def error_received(self, exc: Exception) -> None:
        recover_udp_transport(self.transport, exc)

    def remove_member(self, room_id: int, sender_id: int) -> None:
        """Immediately evict a departed sender's NAT mapping."""
        self.endpoints.pop((room_id, sender_id), None)
        if room_id in self.room_members:
            self.room_members[room_id].discard(sender_id)

    def datagram_received(self, data: bytes, addr: Tuple[str, int]) -> None:
        """
        Invoked on arrival of every raw UDP datagram.
        """
        now = time.time()

        try:
            header, payload = unpack_packet(data)
        except PacketValidationError as e:
            logger.debug(f"[!] Dropped malformed datagram from {addr}: {e}")
            return

        room_id = header["room_id"]
        sender_id = header["sender_id"]
        pkt_type = header["packet_type"]

        # 1. Update/Refresh NAT Reflexive Mapping
        endpoint_key = (room_id, sender_id)
        self.endpoints[endpoint_key] = (addr, now)

        if room_id not in self.room_members:
            self.room_members[room_id] = set()
        self.room_members[room_id].add(sender_id)

        # 2. Handle Packet Types
        if pkt_type == PACKET_TYPE_REGISTER:
            # Send immediate ACK back to client to confirm NAT pinhole
            ack_pkt = pack_packet(
                packet_type=PACKET_TYPE_ACK,
                stream_type=STREAM_TYPE_CONTROL,
                room_id=room_id,
                sender_id=0,  # 0 = relay
                sequence_number=0,
                frame_id=0,
                payload=b"REGISTER_OK",
            )
            self.transport.sendto(ack_pkt, addr)
            logger.info(f"[+] Registered UDP endpoint for User {sender_id} in Room {room_id} at {addr}")
            return

        elif pkt_type == PACKET_TYPE_HEARTBEAT:
            # Heartbeat keepalive; refresh is already complete
            return

        elif pkt_type == PACKET_TYPE_MEDIA:
            # 3. Route media datagram to all other registered participants in room
            members = self.room_members.get(room_id, set())
            for recipient_id in members:
                if recipient_id == sender_id:
                    continue  # Do not echo back to sender

                recipient_key = (room_id, recipient_id)
                recip_info = self.endpoints.get(recipient_key)
                if recip_info:
                    recip_addr, last_seen = recip_info
                    # Check timeout
                    if now - last_seen <= self.endpoint_timeout:
                        self.transport.sendto(data, recip_addr)
                        self.total_packets_relayed += 1
                        self.total_bytes_relayed += len(data)

    def prune_stale_endpoints(self) -> int:
        """Removes endpoints that haven't sent a keepalive or media within endpoint_timeout."""
        now = time.time()
        stale_keys = [
            k for k, (addr, last_seen) in self.endpoints.items()
            if now - last_seen > self.endpoint_timeout
        ]
        for k in stale_keys:
            room_id, sender_id = k
            del self.endpoints[k]
            if room_id in self.room_members:
                self.room_members[room_id].discard(sender_id)
        return len(stale_keys)


class UDPRelayServer:
    """Wrapper to start, manage, and stop the async UDP Media Relay."""

    def __init__(self, host: str = "0.0.0.0", port: int = 9000, endpoint_timeout: float = 30.0):
        self.host = host
        self.port = port
        self.endpoint_timeout = endpoint_timeout
        self.transport: Optional[asyncio.DatagramTransport] = None
        self.protocol: Optional[UDPRelayProtocol] = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.transport, self.protocol = await loop.create_datagram_endpoint(
            lambda: UDPRelayProtocol(endpoint_timeout=self.endpoint_timeout),
            local_addr=(self.host, self.port),
        )
        actual_port = self.transport.get_extra_info("sockname")[1]
        logger.info(f"[+] UDP Relay running on {self.host}:{actual_port}")

    def close(self) -> None:
        if self.transport:
            self.transport.close()
            self.transport = None
            logger.info("[*] UDP Relay stopped.")
