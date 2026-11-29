"""
Unit Tests for Stream Framing Engine (Length-Prefixed Framing)
Tests partial reads, burst concatenations, edge cases, and size limits.
"""

import json
import pytest
from shared.framing import (
    StreamAccumulator,
    encode_frame,
    MessageTooLargeError,
    FramingError,
)


def test_single_frame_encode_and_feed():
    """Verify standard single message frame round-trip."""
    accumulator = StreamAccumulator()
    payload = {"hello": "world", "num": 42}
    frame = encode_frame(payload)

    # 4-byte header + JSON bytes
    assert len(frame) == 4 + len(json.dumps(payload, separators=(',', ':')))

    results = accumulator.feed(frame)
    assert len(results) == 1
    decoded = json.loads(results[0].decode("utf-8"))
    assert decoded == payload
    assert accumulator.buffer_size == 0


def test_fragmented_byte_by_byte_stream():
    """
    Simulates high network fragmentation where the socket delivers
    data 1 or 2 bytes at a time (e.g. tiny MTU or congested path).
    """
    accumulator = StreamAccumulator()
    payload = {"type": "TEST_MESSAGE", "content": "A" * 500}
    frame = encode_frame(payload)

    all_received = []
    # Feed 1 byte at a time
    for i in range(len(frame)):
        frames = accumulator.feed(frame[i : i + 1])
        all_received.extend(frames)

    assert len(all_received) == 1
    decoded = json.loads(all_received[0].decode("utf-8"))
    assert decoded == payload
    assert accumulator.buffer_size == 0


def test_concatenated_burst_messages():
    """
    Simulates TCP packet coalescing (Nagle's algorithm) where multiple
    distinct messages arrive in a single socket read call.
    """
    accumulator = StreamAccumulator()
    msg1 = {"id": 1, "text": "First"}
    msg2 = {"id": 2, "text": "Second"}
    msg3 = {"id": 3, "text": "Third"}

    burst = encode_frame(msg1) + encode_frame(msg2) + encode_frame(msg3)
    frames = accumulator.feed(burst)

    assert len(frames) == 3
    assert json.loads(frames[0].decode("utf-8")) == msg1
    assert json.loads(frames[1].decode("utf-8")) == msg2
    assert json.loads(frames[2].decode("utf-8")) == msg3
    assert accumulator.buffer_size == 0


def test_mixed_fragmentation_and_concatenation():
    """
    Simulates a burst where one message is complete and the next is only half-delivered.
    """
    accumulator = StreamAccumulator()
    msg1 = {"id": 1, "val": "complete"}
    msg2 = {"id": 2, "val": "split-across-reads"}

    f1 = encode_frame(msg1)
    f2 = encode_frame(msg2)

    # First read has complete msg1 and first 10 bytes of msg2
    chunk1 = f1 + f2[:10]
    res1 = accumulator.feed(chunk1)
    assert len(res1) == 1
    assert json.loads(res1[0].decode("utf-8")) == msg1
    assert accumulator.buffer_size == 10

    # Second read has remainder of msg2
    chunk2 = f2[10:]
    res2 = accumulator.feed(chunk2)
    assert len(res2) == 1
    assert json.loads(res2[0].decode("utf-8")) == msg2
    assert accumulator.buffer_size == 0


def test_message_too_large_rejection():
    """
    Ensures that an attacker declaring an oversized message length
    is rejected immediately with MessageTooLargeError to prevent OOM attacks.
    """
    accumulator = StreamAccumulator(max_message_size=1024)  # 1 KB limit for test
    # Craft a malicious header claiming 10 MB payload
    malicious_header = (10 * 1024 * 1024).to_bytes(4, byteorder="big")

    with pytest.raises(MessageTooLargeError):
        accumulator.feed(malicious_header)

    # Buffer should be reset
    assert accumulator.buffer_size == 0
