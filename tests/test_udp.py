"""
Unit & Integration Tests for Custom Binary UDP Packet Protocol & Media Relay
Verifies binary packing/unpacking, packet validation, MTU limits, NAT endpoint registration,
room media forwarding without decryption, sender exclusion, room isolation,
and RFC 3550 jitter and sequence loss detection.
"""

import asyncio
import pytest
from shared.constants import (
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
    UDP_HEADER_SIZE,
    MAX_DATAGRAM_SIZE,
    PACKET_TYPE_MEDIA,
    STREAM_TYPE_AUDIO,
    STREAM_TYPE_VIDEO,
)
from shared.protocol import pack_packet, unpack_packet, PacketValidationError
from server.media.udp_relay import UDPRelayServer
from client_agent.media.udp_client import AsyncUDPClient


def test_packet_pack_and_unpack_roundtrip():
    """Verifies binary header packing and unpacking with exact byte preservation."""
    payload = b"Hello Real-Time Audio Chunk 1234567890"
    nonce = b"123456789012"
    packet = pack_packet(
        packet_type=PACKET_TYPE_MEDIA,
        stream_type=STREAM_TYPE_AUDIO,
        room_id=5001,
        sender_id=42,
        sequence_number=105,
        frame_id=12,
        fragment_index=0,
        total_fragments=1,
        nonce=nonce,
        payload=payload,
    )

    assert len(packet) == UDP_HEADER_SIZE + len(payload)
    header, unpacked_payload = unpack_packet(packet)

    assert header["magic"] == UDP_MAGIC_BYTE
    assert header["version"] == PROTOCOL_VERSION
    assert header["packet_type"] == PACKET_TYPE_MEDIA
    assert header["stream_type"] == STREAM_TYPE_AUDIO
    assert header["room_id"] == 5001
    assert header["sender_id"] == 42
    assert header["sequence_number"] == 105
    assert header["frame_id"] == 12
    assert header["fragment_index"] == 0
    assert header["total_fragments"] == 1
    assert header["nonce"] == nonce
    assert unpacked_payload == payload


def test_packet_validation_errors():
    """Verifies rejection of invalid, malformed, or oversized datagrams."""
    valid = pack_packet(PACKET_TYPE_MEDIA, STREAM_TYPE_AUDIO, 1, 1, 0, payload=b"ok")

    # 1. Truncated packet (< 40 bytes)
    with pytest.raises(PacketValidationError, match="Datagram too short"):
        unpack_packet(valid[:20])

    # 2. Corrupt magic byte
    bad_magic = bytearray(valid)
    bad_magic[0] = 0xAA  # Invalid magic
    with pytest.raises(PacketValidationError, match="Invalid magic byte"):
        unpack_packet(bytes(bad_magic))

    # 3. Invalid version
    bad_ver = bytearray(valid)
    bad_ver[1] = 0x99  # Invalid version
    with pytest.raises(PacketValidationError, match="Unsupported protocol version"):
        unpack_packet(bytes(bad_ver))

    # 4. Total fragments = 0
    with pytest.raises(PacketValidationError, match="Invalid fragmentation"):
        pack_packet(PACKET_TYPE_MEDIA, STREAM_TYPE_AUDIO, 1, 1, 0, total_fragments=0)

    # 5. Exceeding 1200-byte MTU limit
    oversized = b"X" * (MAX_DATAGRAM_SIZE)
    with pytest.raises(PacketValidationError, match="exceeds maximum allowable limit"):
        pack_packet(PACKET_TYPE_MEDIA, STREAM_TYPE_AUDIO, 1, 1, 0, payload=oversized)


@pytest.mark.asyncio
async def test_udp_relay_multi_client_forwarding():
    """
    Spawns UDPRelayServer on an ephemeral port.
    Client 1 (Room 101, User 1) & Client 2 (Room 101, User 2) connect to Room 101.
    Client 3 (Room 999, User 3) connects to Room 999.
    Verifies:
    1. Client 1's media reaches Client 2.
    2. Client 1's media is NOT looped back to Client 1.
    3. Client 3 in Room 999 does NOT receive Client 1's media (Room isolation).
    4. Client 2 tracks sequence numbers and detects packet loss gaps.
    """
    relay = UDPRelayServer(host="127.0.0.1", port=0)
    await relay.start()
    relay_port = relay.transport.get_extra_info("sockname")[1]

    # Create Clients
    c1 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=101, sender_id=1)
    c2 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=101, sender_id=2)
    c3 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=999, sender_id=3)

    c1_received = []
    c2_received = []
    c3_received = []

    c1.register_stream_listener(STREAM_TYPE_AUDIO, lambda h, p: c1_received.append((h, p)))
    c2.register_stream_listener(STREAM_TYPE_AUDIO, lambda h, p: c2_received.append((h, p)))
    c3.register_stream_listener(STREAM_TYPE_AUDIO, lambda h, p: c3_received.append((h, p)))

    await c1.start()
    await c2.start()
    await c3.start()

    try:
        # Register all 3 clients with relay
        assert await c1.register_with_relay() is True
        assert await c2.register_with_relay() is True
        assert await c3.register_with_relay() is True

        # Client 1 transmits an audio media datagram
        test_payload = b"PCM-Audio-Chunk-Frame-1"
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=test_payload, frame_id=1)

        # Allow time for datagram traversal
        await asyncio.sleep(0.1)

        # 1. Client 2 received the packet
        assert len(c2_received) == 1
        h2, p2 = c2_received[0]
        assert p2 == test_payload
        assert h2["sender_id"] == 1
        assert h2["room_id"] == 101

        # 2. Client 1 did NOT receive its own packet (no loopback echo)
        assert len(c1_received) == 0

        # 3. Client 3 (different room 999) received nothing (room isolation)
        assert len(c3_received) == 0

        # 4. Test Packet Loss Detection via sequence jump:
        # Client 1 sends sequence 1, then sequence 4 (skipping 2 and 3)
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=b"Chunk-2")  # seq 1
        # Artificially bump counter to simulate packet drop over network
        c1._sequence_counters[STREAM_TYPE_AUDIO] = 4
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=b"Chunk-5")  # seq 4

        await asyncio.sleep(0.1)
        assert len(c2_received) == 3

        stat = c2.stats[(STREAM_TYPE_AUDIO, 1)]
        # Sequence jumped from 1 to 4 -> detected 2 lost packets (seq 2 and 3)
        assert stat["packets_lost"] == 2

    finally:
        c1.close()
        c2.close()
        c3.close()
        relay.close()


@pytest.mark.asyncio
async def test_udp_relay_survives_closed_peer_port_and_forwards_video():
    """
    Regression test for Windows ProactorEventLoop SIO_UDP_CONNRESET / WinError 10054:
    1. A peer leaves abruptly (closing its UDP socket) while another client sends to the relay.
    2. New clients must still register with the relay and forward fragmented video frames.
    """
    relay = UDPRelayServer(host="127.0.0.1", port=0)
    await relay.start()
    relay_port = relay.transport.get_extra_info("sockname")[1]

    c1 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=202, sender_id=1)
    c2 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=202, sender_id=2)
    c3 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=303, sender_id=1)
    c4 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=303, sender_id=2)

    try:
        await c1.start()
        await c2.start()
        assert await c1.register_with_relay(timeout=1.5) is True
        assert await c2.register_with_relay(timeout=1.5) is True

        # Abruptly close c2's socket and trigger outbound relay traffic to dead port
        c2.close()
        for idx in range(5):
            c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=f"after-close-{idx}".encode())
        await asyncio.sleep(0.1)

        # Relay must remain healthy for new clients & multi-fragment video frames
        await c3.start()
        await c4.start()
        assert await c3.register_with_relay(timeout=1.5) is True
        assert await c4.register_with_relay(timeout=1.5) is True

        assembler = c4.get_frame_assembler(STREAM_TYPE_VIDEO)
        received_frames = []

        def on_video(header, payload):
            frame = assembler.add_fragment(
                sender_id=header["sender_id"],
                frame_id=header["frame_id"],
                fragment_index=header["fragment_index"],
                total_fragments=header["total_fragments"],
                payload=payload,
            )
            if frame is not None:
                received_frames.append(frame)

        c4.register_stream_listener(STREAM_TYPE_VIDEO, on_video)

        fake_jpeg = b"\xff\xd8\xff" + (b"V" * 35000) + b"\xff\xd9"
        frags_sent = c3.send_video_frame(fake_jpeg, stream_type=STREAM_TYPE_VIDEO)
        assert frags_sent > 20

        await asyncio.sleep(0.2)
        assert received_frames == [fake_jpeg]
    finally:
        c1.close()
        c2.close()
        c3.close()
        c4.close()
        relay.close()
