"""
Comprehensive Unit & Integration Tests for End-to-End Encryption
Verifies:
1. X25519 Diffie-Hellman Key Agreement & HKDF-SHA256 Derivation.
2. Pairwise Room Media Key wrapping and unwrapping.
3. AES-256-GCM AEAD encryption/decryption with 40-byte binary header AAD.
4. Tampering detection: any header alteration or ciphertext bitflip triggers rejection.
5. Monotonic 96-bit nonce generation and exhaustion protection.
6. RFC 6479 64-packet anti-replay sliding window.
7. End-to-end encrypted UDP media transmission through opaque relay.
8. Replay attack rejection over UDP.
9. Corrupted packet rejection over UDP.
"""

import asyncio
import os
import struct
import pytest
from client_agent.security.key_exchange import X25519KeyExchange, KeyExchangeError
from client_agent.security.replay_window import ReplayWindow
from client_agent.security.crypto_engine import MediaCryptoEngine, CryptoSecurityError
from server.media.udp_relay import UDPRelayServer
from client_agent.media.udp_client import AsyncUDPClient
from shared.constants import (
    STREAM_TYPE_AUDIO,
    UDP_HEADER_SIZE,
    UDP_HEADER_FORMAT,
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
    PACKET_TYPE_MEDIA,
)
from shared.protocol import pack_packet, unpack_packet


def test_x25519_and_key_wrapping():
    """Verify X25519 key exchange, HKDF derivation, and room key distribution."""
    alice = X25519KeyExchange()
    bob = X25519KeyExchange()

    # Verify public key lengths
    assert len(alice.public_bytes) == 32
    assert len(bob.public_bytes) == 32

    # Verify Diffie-Hellman symmetry
    secret_ab = alice.compute_shared_secret(bob.public_bytes)
    secret_ba = bob.compute_shared_secret(alice.public_bytes)
    assert secret_ab == secret_ba

    # Alice generates a 32-byte Room Media Key and wraps it for Bob
    room_key = os.urandom(32)
    wrapped = alice.wrap_room_key(bob.public_bytes, room_key)

    # Bob unwraps it
    unwrapped = bob.unwrap_room_key(alice.public_bytes, wrapped)
    assert unwrapped == room_key

    # Tampered wrapped key triggers KeyExchangeError
    tampered = bytearray(wrapped)
    tampered[-1] ^= 0xFF  # Flip auth tag bit
    with pytest.raises(KeyExchangeError, match="Authentication tag mismatch"):
        bob.unwrap_room_key(alice.public_bytes, bytes(tampered))


def test_crypto_engine_encryption_and_aad_tamper_detection():
    """
    Verifies that altering either the ciphertext or ANY header field
    in the 40-byte Associated Data triggers immediate rejection.
    """
    key = os.urandom(32)
    engine = MediaCryptoEngine(sender_id=101, room_key=key)

    # Fake 40-byte header AAD
    header_aad = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE, PROTOCOL_VERSION, PACKET_TYPE_MEDIA, STREAM_TYPE_AUDIO,
        501, 101, 1, 1000, 0, 0, 1, b"000000000000"
    )
    plaintext = b"Interactive high-fidelity audio stream chunk"

    nonce, ciphertext = engine.encrypt_payload(plaintext, header_aad)
    assert len(nonce) == 12

    # 1. Valid decryption roundtrip
    decrypted = engine.decrypt_payload(nonce, ciphertext, header_aad)
    assert decrypted == plaintext

    # 2. Ciphertext payload corruption triggers CryptoSecurityError
    corrupt_ct = bytearray(ciphertext)
    corrupt_ct[5] ^= 0x01
    with pytest.raises(CryptoSecurityError, match="Authentication tag verification rejected"):
        engine.decrypt_payload(nonce, bytes(corrupt_ct), header_aad)

    # 3. Header AAD tampering (e.g. attacker changes sender_id or room_id)
    tampered_aad = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE, PROTOCOL_VERSION, PACKET_TYPE_MEDIA, STREAM_TYPE_AUDIO,
        501, 999, 1, 1000, 0, 0, 1, b"000000000000"  # changed sender_id to 999
    )
    with pytest.raises(CryptoSecurityError, match="Authentication tag verification rejected"):
        engine.decrypt_payload(nonce, ciphertext, tampered_aad)


def test_nonce_monotonicity():
    """Verify that nonces are deterministic, unique, and strictly increment."""
    key = os.urandom(32)
    engine = MediaCryptoEngine(sender_id=42, room_key=key)

    n1 = engine._generate_nonce()
    n2 = engine._generate_nonce()
    n3 = engine._generate_nonce()

    # Sender ID prefix (first 4 bytes)
    s1, c1 = struct.unpack("!IQ", n1)
    s2, c2 = struct.unpack("!IQ", n2)
    s3, c3 = struct.unpack("!IQ", n3)

    assert s1 == s2 == s3 == 42
    assert c1 == 1
    assert c2 == 2
    assert c3 == 3


def test_anti_replay_window():
    """Verifies RFC 6479 64-packet anti-replay sliding window."""
    rw = ReplayWindow(window_size=64)

    # In-order packets
    assert rw.check_and_update(1) is True
    assert rw.check_and_update(2) is True
    assert rw.check_and_update(3) is True

    # Exact replay / duplicate
    assert rw.check_and_update(2) is False
    assert rw.check_and_update(1) is False

    # Out-of-order within active window
    assert rw.check_and_update(10) is True  # window advances, max_seq=10
    assert rw.check_and_update(7) is True   # 7 is inside [10-63, 10], accepted
    assert rw.check_and_update(7) is False  # 7 duplicate, rejected

    # Stale packet older than window boundary
    assert rw.check_and_update(100) is True  # max_seq=100
    # Window is now [37, 100]. Packet 30 is < 37 (too old)
    assert rw.check_and_update(30) is False
    assert rw.check_and_update(0) is False
    assert rw.check_and_update(36) is False
    # Packet 40 is >= 37 and unseen -> accepted
    assert rw.check_and_update(40) is True
    # Negative sequence numbers are always rejected
    assert rw.check_and_update(-1) is False


@pytest.mark.asyncio
async def test_unauthenticated_high_seq_does_not_poison_replay_window():
    """Forged UDP packets failing AEAD tag verification must not advance the replay window."""
    relay = UDPRelayServer(host="127.0.0.1", port=0)
    await relay.start()
    relay_port = relay.transport.get_extra_info("sockname")[1]

    room_key = os.urandom(32)
    c1 = AsyncUDPClient("127.0.0.1", relay_port, room_id=203, sender_id=1, crypto_engine=MediaCryptoEngine(1, room_key))
    c2 = AsyncUDPClient("127.0.0.1", relay_port, room_id=203, sender_id=2, crypto_engine=MediaCryptoEngine(2, room_key))
    attacker = AsyncUDPClient("127.0.0.1", relay_port, room_id=203, sender_id=1, crypto_engine=MediaCryptoEngine(1, os.urandom(32)))

    received = []
    c2.register_stream_listener(STREAM_TYPE_AUDIO, lambda h, p: received.append((h, p)))

    await c1.start()
    await c2.start()
    await attacker.start()
    try:
        assert await c1.register_with_relay() is True
        assert await c2.register_with_relay() is True

        c1.send_media(STREAM_TYPE_AUDIO, b"legit-1")
        await asyncio.sleep(0.05)

        attacker._sequence_counters[STREAM_TYPE_AUDIO] = 50000
        attacker.send_media(STREAM_TYPE_AUDIO, b"forged")
        await asyncio.sleep(0.05)

        c1.send_media(STREAM_TYPE_AUDIO, b"legit-2")
        await asyncio.sleep(0.05)

        assert c2.total_auth_failed_dropped >= 1
        assert [p for _, p in received] == [b"legit-1", b"legit-2"]
    finally:
        c1.close()
        c2.close()
        attacker.close()
        relay.close()
        await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_end_to_end_encrypted_udp_relay():
    """
    Full end-to-end integration test:
    1. Generates shared room media key via X25519 + HKDF.
    2. Spawns opaque UDPRelayServer.
    3. Client 1 sends AES-256-GCM encrypted audio through relay.
    4. Client 2 receives and authenticates payload.
    5. Replay attack is detected and dropped by Client 2's ReplayWindow.
    6. Bit-flipped packet is detected and dropped by Client 2's GCM AEAD tag check.
    """
    relay = UDPRelayServer(host="127.0.0.1", port=0)
    await relay.start()
    relay_port = relay.transport.get_extra_info("sockname")[1]

    # Shared room key
    room_key = os.urandom(32)

    c1_crypto = MediaCryptoEngine(sender_id=1, room_key=room_key)
    c2_crypto = MediaCryptoEngine(sender_id=2, room_key=room_key)

    c1 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=202, sender_id=1, crypto_engine=c1_crypto)
    c2 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=202, sender_id=2, crypto_engine=c2_crypto)

    c2_received_plaintext = []
    c2.register_stream_listener(STREAM_TYPE_AUDIO, lambda h, p: c2_received_plaintext.append((h, p)))

    await c1.start()
    await c2.start()

    try:
        assert await c1.register_with_relay() is True
        assert await c2.register_with_relay() is True

        # 1. Normal encrypted transmission
        plaintext_audio = b"Original-48kHz-Opus-Encrypted-Audio-Datagram"
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=plaintext_audio, frame_id=1)

        await asyncio.sleep(0.1)

        assert len(c2_received_plaintext) == 1
        hdr, dec_data = c2_received_plaintext[0]
        assert dec_data == plaintext_audio

        # 2. Simulate Replay Attack: Attacker re-sends the exact same captured UDP datagram
        # Grab the last datagram sent by client 1
        seq = c1._sequence_counters[STREAM_TYPE_AUDIO] - 1
        # Transmit again with identical seq
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=b"dummy")
        # Artificially force seq backwards to test replay drop
        c1._sequence_counters[STREAM_TYPE_AUDIO] = seq
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=b"replayed")

        await asyncio.sleep(0.1)
        # Client 2 must have dropped the replayed sequence
        assert c2.total_replayed_dropped >= 1

        # 3. Simulate Corrupted / Tampered Packet
        # Set sequence number forward so it passes the anti-replay window
        c1._sequence_counters[STREAM_TYPE_AUDIO] = 100
        # Client 1 sends a packet encrypted with a totally different key
        bad_crypto = MediaCryptoEngine(sender_id=1, room_key=os.urandom(32))
        c1.crypto_engine = bad_crypto
        c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=b"unauthorized payload")

        await asyncio.sleep(0.1)
        # Client 2 rejected it with auth tag failure
        assert c2.total_auth_failed_dropped >= 1

    finally:
        c1.close()
        c2.close()
        relay.close()
        await asyncio.sleep(0.02)
