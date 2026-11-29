"""
Phase 7 Test Suite: Video Capture, Fragmentation, Reassembly, Decoding, and Transport

Tests in this file:
  1. test_jpeg_encode_and_decode             — synthetic frame -> JPEG -> ndarray roundtrip
  2. test_video_fragmentation_counts         — large JPEG splits into correct fragment count
  3. test_fragment_reassembly_in_order       — ordered fragments reassemble to original JPEG
  4. test_fragment_reassembly_out_of_order   — scrambled fragments still produce correct JPEG
  5. test_stale_frame_timeout               — incomplete frame is evicted after timeout
  6. test_two_user_encrypted_video_call      — full pipeline: synthetic capture -> JPEG
                                               -> fragment -> AES-256-GCM encrypt -> UDP relay
                                               -> decrypt -> reassemble -> decode (async, network)
"""

import asyncio
import os
import random
import time

import cv2
import numpy as np
import pytest

from shared.constants import (
    MAX_MEDIA_PAYLOAD_SIZE,
    STREAM_TYPE_VIDEO,
)
from client_agent.media.video_decoder import decode_frame, encode_frame
from client_agent.media.video_fragmenter import fragment_frame, FragmentInfo
from client_agent.media.frame_assembler import FrameAssembler
from client_agent.media.video_capture import VideoCapture


# ---------------------------------------------------------------------------
# Helper: generate a known synthetic JPEG
# ---------------------------------------------------------------------------

def _make_synthetic_jpeg(width: int = 320, height: int = 240, quality: int = 60) -> bytes:
    """Create a solid-colour NumPy frame and JPEG-encode it."""
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:] = (100, 160, 220)   # blue-ish BGR
    cv2.putText(
        frame, "TEST",
        (10, height // 2),
        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2, cv2.LINE_AA,
    )
    jpeg = encode_frame(frame, quality=quality)
    assert jpeg is not None, "encode_frame() returned None for valid NumPy frame"
    return jpeg


# ---------------------------------------------------------------------------
# Test 1: JPEG encode → decode roundtrip via VideoDecoder
# ---------------------------------------------------------------------------

class TestJpegEncodeAndDecode:
    """
    Concept: JPEG encode/decode must be lossless enough that:
      - dimensions are preserved exactly
      - dtype is uint8
      - colour is roughly correct (JPEG is lossy; exact pixel equality is not required)
    """

    def test_jpeg_encode_and_decode(self):
        width, height = 320, 240
        original = np.zeros((height, width, 3), dtype=np.uint8)
        original[:] = (80, 150, 200)

        jpeg_bytes = encode_frame(original, quality=90)
        assert jpeg_bytes is not None
        assert len(jpeg_bytes) > 100, "JPEG bytes too short – likely encoding error"
        # JPEG magic bytes: 0xFF 0xD8
        assert jpeg_bytes[:2] == b"\xff\xd8", "Output is not a valid JPEG"

        decoded = decode_frame(jpeg_bytes)
        assert decoded is not None, "decode_frame() returned None for valid JPEG"
        assert decoded.shape == (height, width, 3)
        assert decoded.dtype == np.uint8

        # JPEG is lossy – mean colour should be close (within ±20 per channel)
        mean_decoded = decoded.mean(axis=(0, 1))
        mean_original = original.mean(axis=(0, 1))
        for c in range(3):
            assert abs(float(mean_decoded[c]) - float(mean_original[c])) < 20, (
                f"Channel {c}: decoded mean {mean_decoded[c]:.1f} differs too much "
                f"from original {mean_original[c]:.1f}"
            )

    def test_decode_invalid_bytes_returns_none(self):
        result = decode_frame(b"\x00\x01\x02garbage")
        assert result is None

    def test_decode_empty_bytes_returns_none(self):
        result = decode_frame(b"")
        assert result is None


# ---------------------------------------------------------------------------
# Test 2: Video Fragmentation counts
# ---------------------------------------------------------------------------

class TestVideoFragmentation:
    """
    Concept: fragment_frame() must split any JPEG into fragments each of
    at most MAX_MEDIA_PAYLOAD_SIZE bytes, with correct metadata.
    """

    def test_small_jpeg_is_one_fragment(self):
        """A JPEG smaller than MAX_MEDIA_PAYLOAD_SIZE must produce exactly 1 fragment."""
        # Create a tiny 32x24 JPEG that is definitely < 1144 bytes
        tiny_frame = np.zeros((24, 32, 3), dtype=np.uint8)
        tiny_frame[:] = (200, 100, 50)
        jpeg = encode_frame(tiny_frame, quality=10)
        assert jpeg is not None
        assert len(jpeg) <= MAX_MEDIA_PAYLOAD_SIZE, (
            f"Test assumption violated: tiny JPEG is {len(jpeg)} bytes, "
            f"expected <= {MAX_MEDIA_PAYLOAD_SIZE}"
        )

        frags = fragment_frame(jpeg, frame_id=42)
        assert len(frags) == 1
        f = frags[0]
        assert f.frame_id == 42
        assert f.fragment_index == 0
        assert f.total_fragments == 1
        assert f.stream_type == STREAM_TYPE_VIDEO
        assert f.payload == jpeg

    def test_large_jpeg_fragments_correctly(self):
        """A 320x240 high-quality JPEG will exceed 1144 bytes and must be multi-fragment."""
        jpeg = _make_synthetic_jpeg(width=640, height=480, quality=85)

        # Confirm it exceeds the payload limit
        assert len(jpeg) > MAX_MEDIA_PAYLOAD_SIZE, (
            f"Test assumption: 640x480 Q85 JPEG ({len(jpeg)} bytes) must be "
            f"> {MAX_MEDIA_PAYLOAD_SIZE} bytes.  Adjust quality or resolution."
        )

        import math
        expected_count = math.ceil(len(jpeg) / MAX_MEDIA_PAYLOAD_SIZE)
        frags = fragment_frame(jpeg, frame_id=99, stream_type=STREAM_TYPE_VIDEO)

        assert len(frags) == expected_count, (
            f"Expected {expected_count} fragments, got {len(frags)}"
        )

        # Every fragment must reference the same frame and agree on total_fragments
        for i, frag in enumerate(frags):
            assert frag.frame_id == 99
            assert frag.fragment_index == i
            assert frag.total_fragments == expected_count
            assert len(frag.payload) <= MAX_MEDIA_PAYLOAD_SIZE

        # Last fragment may be smaller
        last = frags[-1]
        remainder = len(jpeg) % MAX_MEDIA_PAYLOAD_SIZE
        if remainder:
            assert len(last.payload) == remainder

    def test_reassembly_produces_original_jpeg(self):
        """Reassembling all fragments must reproduce the original byte-for-byte."""
        jpeg = _make_synthetic_jpeg(width=640, height=480, quality=80)
        frags = fragment_frame(jpeg, frame_id=7)
        reassembled = b"".join(f.payload for f in frags)
        assert reassembled == jpeg

    def test_empty_jpeg_raises(self):
        with pytest.raises(ValueError):
            fragment_frame(b"", frame_id=1)


# ---------------------------------------------------------------------------
# Test 3: FrameAssembler – in-order delivery
# ---------------------------------------------------------------------------

class TestFrameAssemblerInOrder:
    """
    Concept: even when fragments arrive in the correct order, the assembler
    must only emit the complete frame, not partial results.
    """

    def test_assembler_in_order(self):
        jpeg = _make_synthetic_jpeg(width=640, height=480, quality=80)
        frags = fragment_frame(jpeg, frame_id=1)

        assembler = FrameAssembler()
        result = None
        for frag in frags:
            result = assembler.add_fragment(
                sender_id=1,
                frame_id=frag.frame_id,
                fragment_index=frag.fragment_index,
                total_fragments=frag.total_fragments,
                payload=frag.payload,
            )
            if frag.fragment_index < frag.total_fragments - 1:
                assert result is None, (
                    f"Expected None after fragment {frag.fragment_index}, "
                    f"but got {len(result)} bytes"
                )

        # Last fragment must complete the frame
        assert result is not None
        assert result == jpeg
        assert assembler.frames_completed == 1
        assert assembler.frames_expired == 0


# ---------------------------------------------------------------------------
# Test 4: FrameAssembler – out-of-order delivery
# ---------------------------------------------------------------------------

class TestFrameAssemblerOutOfOrder:
    """
    Concept: UDP does not guarantee delivery order.  Fragments of the same frame
    may arrive in any sequence.  The assembler must buffer them all and only emit
    the complete frame when every fragment has been received.
    """

    def test_assembler_out_of_order(self):
        jpeg = _make_synthetic_jpeg(width=640, height=480, quality=75)
        frags = fragment_frame(jpeg, frame_id=5)
        assert len(frags) > 1, "Need > 1 fragment for out-of-order test; increase resolution/quality"

        # Shuffle the fragment list
        shuffled = frags[:]
        random.shuffle(shuffled)

        assembler = FrameAssembler()
        complete_frame = None
        for frag in shuffled:
            result = assembler.add_fragment(
                sender_id=2,
                frame_id=frag.frame_id,
                fragment_index=frag.fragment_index,
                total_fragments=frag.total_fragments,
                payload=frag.payload,
            )
            if result is not None:
                complete_frame = result

        assert complete_frame is not None, "Frame was never completed despite all fragments being added"
        assert complete_frame == jpeg, "Reassembled JPEG does not match original"
        assert assembler.frames_completed == 1

    def test_assembler_multiple_frames_interleaved(self):
        """Fragments from two different frame_ids interleaved; each must reassemble independently."""
        jpeg_a = _make_synthetic_jpeg(width=320, height=240, quality=80)
        jpeg_b = _make_synthetic_jpeg(width=320, height=240, quality=70)

        frags_a = fragment_frame(jpeg_a, frame_id=10)
        frags_b = fragment_frame(jpeg_b, frame_id=11)

        # Interleave by zipping and extending
        combined = []
        for a, b in zip(frags_a, frags_b):
            combined.append(a)
            combined.append(b)
        # append remainder if one list is longer
        for x in frags_a[len(frags_b):]:
            combined.append(x)
        for x in frags_b[len(frags_a):]:
            combined.append(x)

        assembler = FrameAssembler()
        completed = {}
        for frag in combined:
            result = assembler.add_fragment(
                sender_id=1,
                frame_id=frag.frame_id,
                fragment_index=frag.fragment_index,
                total_fragments=frag.total_fragments,
                payload=frag.payload,
            )
            if result is not None:
                completed[frag.frame_id] = result

        assert 10 in completed, "Frame 10 was never completed"
        assert 11 in completed, "Frame 11 was never completed"
        assert completed[10] == jpeg_a
        assert completed[11] == jpeg_b


# ---------------------------------------------------------------------------
# Test 5: Stale Frame Timeout
# ---------------------------------------------------------------------------

class TestStaleFrameTimeout:
    """
    Concept: if one fragment of a frame is lost in transit, the receiver will
    never see a complete set.  The assembler must time out such partial frames
    after FRAME_TIMEOUT_S to prevent memory leaks.
    """

    def test_stale_frame_is_discarded(self):
        jpeg = _make_synthetic_jpeg(width=640, height=480, quality=80)
        frags = fragment_frame(jpeg, frame_id=99)
        assert len(frags) >= 2, "Need >= 2 fragments to simulate a lost one"

        expired_calls = []

        assembler = FrameAssembler(
            frame_timeout_s=0.05,          # Very short timeout for testing (50 ms)
            on_frame_expired=lambda sid, fid, recv, total: expired_calls.append(
                (sid, fid, recv, total)
            ),
        )

        # Add all fragments EXCEPT the last one
        for frag in frags[:-1]:
            result = assembler.add_fragment(
                sender_id=5,
                frame_id=frag.frame_id,
                fragment_index=frag.fragment_index,
                total_fragments=frag.total_fragments,
                payload=frag.payload,
            )
            assert result is None   # frame must NOT be complete

        # Wait for the timeout to elapse
        time.sleep(0.1)

        # Trigger expiry check by adding a NEW frame (this calls _expire_stale internally)
        assembler.add_fragment(
            sender_id=5,
            frame_id=100,       # different frame_id to trigger cleanup
            fragment_index=0,
            total_fragments=1,
            payload=b"x" * 10,
        )

        # Also call explicitly in case the internal cleanup path wasn't hit
        assembler.expire_all_stale()

        assert assembler.frames_expired >= 1, (
            "Expected at least 1 stale frame to be evicted after timeout"
        )
        assert len(expired_calls) >= 1
        sid, fid, recv, total = expired_calls[0]
        assert sid == 5
        assert fid == 99
        assert recv == len(frags) - 1       # all but the missing last fragment


# ---------------------------------------------------------------------------
# Test 6: Two-user Encrypted Video Call (full pipeline, requires network)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_two_user_encrypted_video_call():
    """
    Full end-to-end video pipeline test across a live UDP relay:

    Alice (sender):
      synthetic JPEG -> fragment_frame -> AES-256-GCM encrypt -> UDP relay

    Bob (receiver):
      UDP relay -> AES-256-GCM decrypt -> FrameAssembler -> decode_frame -> np.ndarray

    Verification:
      - Bob's decoded frame has the same dimensions as Alice's original frame
      - FrameAssembler reports 1 completed frame
      - No auth-failure drops
      - No replay drops
    """
    from server.media.udp_relay import UDPRelayServer
    from client_agent.media.udp_client import AsyncUDPClient
    from client_agent.security.crypto_engine import MediaCryptoEngine

    RELAY_HOST = "127.0.0.1"
    RELAY_PORT = 9050   # separate port to avoid conflict with other tests
    ROOM_ID = 42
    ALICE_ID = 10
    BOB_ID = 20

    # Shared AES-256-GCM room key (in real operation this comes via key exchange over TLS)
    shared_key = os.urandom(32)

    # --- Start relay ---
    relay = UDPRelayServer(host=RELAY_HOST, port=RELAY_PORT)
    relay_task = asyncio.create_task(relay.start())
    await asyncio.sleep(0.1)

    # --- Create Alice and Bob ---
    alice_crypto = MediaCryptoEngine(sender_id=ALICE_ID, room_key=shared_key)
    bob_crypto = MediaCryptoEngine(sender_id=BOB_ID, room_key=shared_key)

    alice = AsyncUDPClient(RELAY_HOST, RELAY_PORT, room_id=ROOM_ID, sender_id=ALICE_ID, crypto_engine=alice_crypto)
    bob = AsyncUDPClient(RELAY_HOST, RELAY_PORT, room_id=ROOM_ID, sender_id=BOB_ID, crypto_engine=bob_crypto)

    await alice.start()
    await bob.start()

    # Register with relay
    alice_ok = await alice.register_with_relay(timeout=2.0)
    bob_ok = await bob.register_with_relay(timeout=2.0)
    assert alice_ok, "Alice failed to register with UDP relay"
    assert bob_ok, "Bob failed to register with UDP relay"

    # --- Bob's frame assembler ---
    bob_assembler = bob.get_frame_assembler(STREAM_TYPE_VIDEO)
    bob_received_frames = []

    def bob_video_listener(header: dict, payload: bytes):
        result = bob_assembler.add_fragment(
            sender_id=header["sender_id"],
            frame_id=header["frame_id"],
            fragment_index=header["fragment_index"],
            total_fragments=header["total_fragments"],
            payload=payload,
        )
        if result is not None:
            decoded = decode_frame(result)
            if decoded is not None:
                bob_received_frames.append(decoded)

    bob.register_stream_listener(STREAM_TYPE_VIDEO, bob_video_listener)

    # --- Alice sends one video frame ---
    # 640x480 synthetic frame is reliably multi-fragment
    jpeg_bytes = _make_synthetic_jpeg(width=640, height=480, quality=80)
    original_h, original_w = 480, 640

    num_fragments = alice.send_video_frame(jpeg_bytes, stream_type=STREAM_TYPE_VIDEO)
    assert num_fragments > 1, (
        f"Expected > 1 fragment for 640x480 Q80 frame, got {num_fragments}"
    )

    # --- Wait for Bob to receive and reassemble ---
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and len(bob_received_frames) == 0:
        await asyncio.sleep(0.05)

    # --- Assertions ---
    assert len(bob_received_frames) >= 1, (
        "Bob did not receive any complete video frames within 3 seconds"
    )

    decoded_frame = bob_received_frames[0]
    assert decoded_frame.shape[0] == original_h, (
        f"Height mismatch: expected {original_h}, got {decoded_frame.shape[0]}"
    )
    assert decoded_frame.shape[1] == original_w, (
        f"Width mismatch: expected {original_w}, got {decoded_frame.shape[1]}"
    )
    assert decoded_frame.shape[2] == 3
    assert decoded_frame.dtype == np.uint8

    assert bob.total_auth_failed_dropped == 0, (
        f"Bob dropped {bob.total_auth_failed_dropped} auth-failed fragments"
    )
    assert bob.total_replayed_dropped == 0, (
        f"Bob dropped {bob.total_replayed_dropped} replayed fragments"
    )
    assert bob_assembler.frames_completed >= 1

    # --- Cleanup ---
    alice.close()
    bob.close()
    relay_task.cancel()
    try:
        await relay_task
    except (asyncio.CancelledError, Exception):
        pass
