"""
Binary UDP Media Packet Protocol Engine
Implements struct packing, unpacking, validation, and serialization
for the 44-byte binary datagram header.
Header Format: '!BBBBIIIIHH12s' (44 bytes total, big-endian)
"""

import struct
import time
from typing import Any, Dict, Optional, Tuple
from shared.constants import (
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
    UDP_HEADER_FORMAT,
    UDP_HEADER_SIZE,
    MAX_DATAGRAM_SIZE,
    PACKET_TYPE_MEDIA,
    PACKET_TYPE_HEARTBEAT,
    PACKET_TYPE_REGISTER,
    STREAM_TYPE_AUDIO,
    STREAM_TYPE_VIDEO,
    STREAM_TYPE_SCREEN,
)


class PacketValidationError(Exception):
    """Raised when an incoming UDP datagram violates format or protocol constraints."""
    pass


def pack_packet(
    packet_type: int,
    stream_type: int,
    room_id: int,
    sender_id: int,
    sequence_number: int,
    timestamp_ms: Optional[int] = None,
    frame_id: int = 0,
    fragment_index: int = 0,
    total_fragments: int = 1,
    nonce: bytes = b"\x00" * 12,
    payload: bytes = b"",
) -> bytes:
    """
    Packs binary header and variable payload into a UDP datagram.
    """
    if len(nonce) != 12:
        raise ValueError(f"Nonce must be exactly 12 bytes (got {len(nonce)})")

    if total_fragments == 0 or fragment_index >= total_fragments:
        raise PacketValidationError(
            f"Invalid fragmentation: index {fragment_index} out of total {total_fragments}"
        )

    ts = timestamp_ms if timestamp_ms is not None else int((time.time() * 1000) % 0xFFFFFFFF)

    header_bytes = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE,
        PROTOCOL_VERSION,
        packet_type,
        stream_type,
        room_id,
        sender_id,
        sequence_number,
        ts,
        frame_id,
        fragment_index,
        total_fragments,
        nonce,
    )

    total_len = len(header_bytes) + len(payload)
    if total_len > MAX_DATAGRAM_SIZE:
        raise PacketValidationError(
            f"Datagram size ({total_len} bytes) exceeds maximum allowable limit ({MAX_DATAGRAM_SIZE} bytes)"
        )

    return header_bytes + payload


def unpack_packet(data: bytes) -> Tuple[Dict[str, Any], bytes]:
    """
    Validates and unpacks a raw incoming datagram.
    Returns:
        header_dict: parsed metadata dictionary
        payload: raw byte payload
    """
    if len(data) < UDP_HEADER_SIZE:
        raise PacketValidationError(
            f"Datagram too short: received {len(data)} bytes, expected at least {UDP_HEADER_SIZE}"
        )

    if len(data) > MAX_DATAGRAM_SIZE:
        raise PacketValidationError(
            f"Datagram exceeds MTU ceiling: received {len(data)} bytes, maximum is {MAX_DATAGRAM_SIZE}"
        )

    header_raw = data[:UDP_HEADER_SIZE]
    payload = data[UDP_HEADER_SIZE:]

    (
        magic,
        version,
        packet_type,
        stream_type,
        room_id,
        sender_id,
        sequence_number,
        timestamp_ms,
        frame_id,
        fragment_index,
        total_fragments,
        nonce,
    ) = struct.unpack(UDP_HEADER_FORMAT, header_raw)

    # Strict Validation
    if magic != UDP_MAGIC_BYTE:
        raise PacketValidationError(f"Invalid magic byte: 0x{magic:02X} (expected 0x{UDP_MAGIC_BYTE:02X})")

    if version != PROTOCOL_VERSION:
        raise PacketValidationError(f"Unsupported protocol version: {version}")

    if total_fragments == 0 or fragment_index >= total_fragments:
        raise PacketValidationError(
            f"Invalid fragmentation: index {fragment_index} out of total {total_fragments}"
        )

    header = {
        "magic": magic,
        "version": version,
        "packet_type": packet_type,
        "stream_type": stream_type,
        "room_id": room_id,
        "sender_id": sender_id,
        "sequence_number": sequence_number,
        "timestamp_ms": timestamp_ms,
        "frame_id": frame_id,
        "fragment_index": fragment_index,
        "total_fragments": total_fragments,
        "nonce": nonce,
    }

    return header, payload
