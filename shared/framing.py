"""
Stream Framing Engine (Length-Prefixed Protocol)
Solves TCP byte-stream fragmentation, concatenation, and Nagle's algorithm coalescence.
Prepends a 4-byte big-endian unsigned integer (!I) representing payload length.
"""

import json
import struct
from typing import List, Optional, Union
from shared.constants import (
    TCP_LENGTH_PREFIX_FORMAT,
    TCP_LENGTH_PREFIX_SIZE,
    MAX_TCP_MESSAGE_SIZE,
)


class FramingError(Exception):
    """Raised when framing constraints are violated or stream data is corrupt."""
    pass


class MessageTooLargeError(FramingError):
    """Raised when incoming message length header exceeds MAX_TCP_MESSAGE_SIZE."""
    pass


def encode_frame(payload: Union[dict, str, bytes]) -> bytes:
    """
    Encodes a payload into a length-prefixed binary frame.
    Supports dictionaries (auto-serialized to UTF-8 JSON), strings, or raw bytes.
    """
    if isinstance(payload, dict):
        raw_bytes = json.dumps(payload, separators=(',', ':')).encode("utf-8")
    elif isinstance(payload, str):
        raw_bytes = payload.encode("utf-8")
    elif isinstance(payload, (bytes, bytearray)):
        raw_bytes = bytes(payload)
    else:
        raise TypeError(f"Unsupported payload type for framing: {type(payload)}")

    length = len(raw_bytes)
    if length > MAX_TCP_MESSAGE_SIZE:
        raise MessageTooLargeError(
            f"Payload size ({length} bytes) exceeds maximum allowable limit ({MAX_TCP_MESSAGE_SIZE} bytes)"
        )

    header = struct.pack(TCP_LENGTH_PREFIX_FORMAT, length)
    return header + raw_bytes


class StreamAccumulator:
    """
    Maintains an internal buffer for incoming TCP byte streams.
    Correctly assembles fragmented packets, extracts complete frames,
    and handles multiple concatenated messages arriving in a single socket read.
    """

    def __init__(self, max_message_size: int = MAX_TCP_MESSAGE_SIZE):
        self._buffer = bytearray()
        self._max_message_size = max_message_size

    def feed(self, chunk: bytes) -> List[bytes]:
        """
        Feeds newly received raw bytes from the socket into the accumulator.
        Returns a list of complete raw frame payloads (without length prefixes).
        """
        if not chunk:
            return []

        self._buffer.extend(chunk)
        frames: List[bytes] = []

        while len(self._buffer) >= TCP_LENGTH_PREFIX_SIZE:
            # Peek at the 4-byte length prefix
            prefix_bytes = self._buffer[:TCP_LENGTH_PREFIX_SIZE]
            (expected_length,) = struct.unpack(TCP_LENGTH_PREFIX_FORMAT, prefix_bytes)

            if expected_length > self._max_message_size:
                # Security: Reset buffer to prevent memory exhaustion and abort stream
                self._buffer.clear()
                raise MessageTooLargeError(
                    f"Frame declared length {expected_length} bytes exceeds ceiling {self._max_message_size}"
                )

            total_frame_size = TCP_LENGTH_PREFIX_SIZE + expected_length

            # Check if the complete frame has arrived
            if len(self._buffer) < total_frame_size:
                # Frame is incomplete; await subsequent socket reads
                break

            # Complete frame arrived: extract payload and slice internal buffer
            payload = bytes(self._buffer[TCP_LENGTH_PREFIX_SIZE:total_frame_size])
            del self._buffer[:total_frame_size]
            frames.append(payload)

        return frames

    def reset(self) -> None:
        """Clears the accumulator buffer."""
        self._buffer.clear()

    @property
    def buffer_size(self) -> int:
        return len(self._buffer)
