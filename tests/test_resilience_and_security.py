"""
Phase 11 Test Suite: Network Resiliency, Reconnection & Security Hardening

Tests in this file:
  1. test_udp_audio_packet_loss_concealment       — Jitter buffer handles lost packets with PLC
  2. test_udp_video_incomplete_frame_expiration  — Assembler purges lost fragments without leak
  3. test_aad_tamper_defense                     — Header bit-flip rejected by AES-GCM tag check
  4. test_replay_attack_defense                  — Captured datagram replay rejected by RFC 6479 window
  5. test_tcp_client_reconnection_backoff        — Client automatically reconnects with backoff
  6. test_server_rate_limiting                   — Request flood triggers RATE_LIMIT_EXCEEDED
  7. test_session_token_security_and_expiry      — Expired, forged, and revoked tokens rejected
"""

import asyncio
import os
import struct
import time
import numpy as np
import pytest

from shared.constants import (
    STREAM_TYPE_AUDIO,
    STREAM_TYPE_VIDEO,
    UDP_HEADER_FORMAT,
    UDP_MAGIC_BYTE,
    PROTOCOL_VERSION,
    PACKET_TYPE_MEDIA,
)
from shared.messages import create_message, MSG_PING, MSG_ERROR
from shared.protocol import pack_packet, unpack_packet
from server.control.tcp_server import AsyncTCPServer
from server.security.tls_context import create_server_ssl_context
from server.security.token_manager import TokenManager
from client_agent.control.tcp_client import AsyncTCPClient
from client_agent.security.tls_context import create_client_ssl_context
from client_agent.security.crypto_engine import MediaCryptoEngine, CryptoSecurityError
from client_agent.security.replay_window import ReplayWindow
from client_agent.media.audio_codec import AudioCodec
from client_agent.media.jitter_buffer import JitterBuffer
from client_agent.media.frame_assembler import FrameAssembler
from client_agent.media.video_fragmenter import fragment_frame
from client_agent.media.udp_client import AsyncUDPClient
from server.media.udp_relay import UDPRelayServer


HOST = "127.0.0.1"
CA_CERT = "certificates/ca.crt"
SERVER_CERT = "certificates/server.crt"
SERVER_KEY = "certificates/server.key"


# ---------------------------------------------------------------------------
# 1. Audio Resiliency: Packet Loss Concealment (PLC)
# ---------------------------------------------------------------------------

def test_udp_audio_packet_loss_concealment():
    """Verify that when audio packets are dropped, JitterBuffer applies PLC without distortion."""
    jb = JitterBuffer(frame_duration_ms=20, sample_rate=48000, target_delay_frames=1)

    # 48000 Hz, 20 ms = 960 samples (1920 bytes PCM16)
    silence = b"\x00" * 1920
    tone_samples = (np.ones(960, dtype=np.int16) * 4000).tobytes()

    # Enqueue sequence 0 and sequence 1
    jb.push(0, tone_samples)
    jb.push(1, tone_samples)

    # Playout frame 0 and frame 1
    out0 = jb.get_frame()
    out1 = jb.get_frame()
    assert len(out0) == 1920
    assert len(out1) == 1920

    # Sequence 2 is DROPPED in the network! (we do not push seq 2)
    # Next get_frame() should detect gap and generate a 50% amplitude-decayed concealment frame
    plc_frame = jb.get_frame()
    assert len(plc_frame) == 1920
    assert jb.total_frames_concealed == 1

    plc_samples = np.frombuffer(plc_frame, dtype=np.int16)
    expected_decayed = int(4000 * 0.5)
    assert np.allclose(plc_samples, expected_decayed, atol=2)

    # Now sequence 3 arrives and plays normally
    jb.push(3, tone_samples)
    out3 = jb.get_frame()
    assert out3 == tone_samples


# ---------------------------------------------------------------------------
# 2. Video Resiliency: Incomplete Frame Timeout
# ---------------------------------------------------------------------------

def test_udp_video_incomplete_frame_expiration():
    """Verify that damaged frames with missing fragments are purged without blocking subsequent frames."""
    assembler = FrameAssembler(frame_timeout_s=0.05)  # 50 ms timeout

    raw_frame_data = b"X" * 3000
    frags = fragment_frame(raw_frame_data, frame_id=10, max_payload=1000)
    assert len(frags) == 3

    # Add fragment 0 and fragment 2 (fragment 1 is LOST)
    r0 = assembler.add_fragment(1, 10, 0, 3, frags[0].payload)
    r2 = assembler.add_fragment(1, 10, 2, 3, frags[2].payload)
    assert r0 is None
    assert r2 is None

    # Wait for frame timeout to elapse
    time.sleep(0.08)
    assembler.expire_all_stale()
    assert assembler.frames_expired >= 1

    # An intact frame 11 arrives -> must reassemble cleanly
    frags11 = fragment_frame(b"IntactFrame", frame_id=11, max_payload=1000)
    r11 = assembler.add_fragment(1, 11, 0, 1, frags11[0].payload)
    assert r11 == b"IntactFrame"
    assert assembler.frames_completed == 1


# ---------------------------------------------------------------------------
# 3. Security: AAD Tampering Defense
# ---------------------------------------------------------------------------

def test_aad_tamper_defense():
    """Verify that tampering with any routing byte in the 40-byte header fails AEAD authentication."""
    sender_id = 42
    room_id = 999
    key = os.urandom(32)
    crypto = MediaCryptoEngine(sender_id=sender_id, room_key=key)

    plaintext = b"TopSecretMediaPayload"
    seq = 1
    ts = 1000
    frame_id = 0
    frag_idx = 0
    total_frags = 1
    nonce = crypto._generate_nonce()

    # Pack valid 40-byte header as AAD
    header_aad = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE,
        PROTOCOL_VERSION,
        PACKET_TYPE_MEDIA,
        STREAM_TYPE_AUDIO,
        room_id,
        sender_id,
        seq,
        ts,
        frame_id,
        frag_idx,
        total_frags,
        nonce,
    )
    ciphertext = crypto._aesgcm.encrypt(nonce, plaintext, header_aad)

    # 1. Normal decryption succeeds
    decrypted = crypto.decrypt_payload(nonce, ciphertext, header_aad)
    assert decrypted == plaintext

    # 2. Tamper Attack: Attacker alters room_id from 999 to 888 in header AAD
    tampered_aad = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE,
        PROTOCOL_VERSION,
        PACKET_TYPE_MEDIA,
        STREAM_TYPE_AUDIO,
        888,  # Mutated room_id!
        sender_id,
        seq,
        ts,
        frame_id,
        frag_idx,
        total_frags,
        nonce,
    )
    with pytest.raises(CryptoSecurityError):
        crypto.decrypt_payload(nonce, ciphertext, tampered_aad)

    # 3. Tamper Attack: Attacker alters sender_id in header AAD
    tampered_sender_aad = struct.pack(
        UDP_HEADER_FORMAT,
        UDP_MAGIC_BYTE,
        PROTOCOL_VERSION,
        PACKET_TYPE_MEDIA,
        STREAM_TYPE_AUDIO,
        room_id,
        9999,  # Mutated sender_id!
        seq,
        ts,
        frame_id,
        frag_idx,
        total_frags,
        nonce,
    )
    with pytest.raises(CryptoSecurityError):
        crypto.decrypt_payload(nonce, ciphertext, tampered_sender_aad)


# ---------------------------------------------------------------------------
# 4. Security: Anti-Replay Sliding Window (RFC 6479)
# ---------------------------------------------------------------------------

def test_replay_attack_defense():
    """Verify that duplicate and old packets outside the 64-packet window are rejected."""
    window = ReplayWindow(window_size=64)

    # First packet passes
    assert window.check_and_update(100) is True

    # Immediate replay of seq 100 is rejected
    assert window.check_and_update(100) is False

    # Out-of-order in-window packets pass
    assert window.check_and_update(90) is True
    assert window.check_and_update(95) is True

    # Replay of seq 90 is rejected
    assert window.check_and_update(90) is False

    # Advance window forward to seq 200
    assert window.check_and_update(200) is True

    # Sequence 100 is now behind the sliding window (200 - 64 = 136) -> strictly rejected!
    assert window.check_and_update(100) is False


# ---------------------------------------------------------------------------
# 5. Resiliency: TCP Client Reconnection Backoff
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_tcp_client_reconnection_backoff():
    """Verify that AsyncTCPClient can automatically reconnect with backoff after server restarts."""
    tcp_port = 9450
    server_ssl = create_server_ssl_context(SERVER_CERT, SERVER_KEY)
    server = AsyncTCPServer(host=HOST, port=tcp_port, ssl_context=server_ssl)
    await server.start()

    client_ssl = create_client_ssl_context(CA_CERT, check_hostname=False)
    client = AsyncTCPClient(HOST, tcp_port, ssl_context=client_ssl, check_hostname=False)
    await client.connect()
    assert client.is_connected is True

    # Measure initial RTT ping
    rtt = await client.ping()
    assert rtt >= 0.0

    # Stop server to simulate server crash / network severance
    await server.stop()
    await client.disconnect()
    await asyncio.sleep(0.1)

    # Restart server on same port
    server2 = AsyncTCPServer(host=HOST, port=tcp_port, ssl_context=server_ssl)
    await server2.start()

    try:
        # Client triggers reconnect with backoff
        ok = await client.reconnect(max_attempts=3, base_delay=0.1, max_delay=0.5)
        assert ok is True
        assert client.is_connected is True

        # Verify communication is restored
        rtt2 = await client.ping()
        assert rtt2 >= 0.0
    finally:
        await client.close()
        await server2.stop()
        await asyncio.sleep(0.02)


# ---------------------------------------------------------------------------
# 6. Security: Server Rate Limiting
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_server_rate_limiting():
    """Verify that flooding the server with messages triggers RATE_LIMIT_EXCEEDED."""
    tcp_port = 9451
    server_ssl = create_server_ssl_context(SERVER_CERT, SERVER_KEY)
    server = AsyncTCPServer(host=HOST, port=tcp_port, ssl_context=server_ssl)
    await server.start()

    client_ssl = create_client_ssl_context(CA_CERT, check_hostname=False)
    client = AsyncTCPClient(HOST, tcp_port, ssl_context=client_ssl, check_hostname=False)
    await client.connect()

    received_errors = []
    async def on_msg(m):
        if m.get("payload", {}).get("error") == "RATE_LIMIT_EXCEEDED":
            received_errors.append(True)

    client.set_message_handler(on_msg)

    try:
        # Rapidly fire 60 PING requests (exceeding rate_limit_max_msgs = 50 per sec)
        for i in range(60):
            msg = create_message(MSG_PING, "test_client", payload={"client_timestamp": time.time()})
            await client.send_message(msg)

        await asyncio.sleep(0.2)
        assert len(received_errors) >= 1, "Server failed to rate-limit message flood"
    finally:
        await client.close()
        await server.stop()
        await asyncio.sleep(0.02)


# ---------------------------------------------------------------------------
# 7. Security: Session Token Security & Expiry
# ---------------------------------------------------------------------------

def test_session_token_security_and_expiry():
    """Verify that TokenManager enforces expiration, validates signatures, and rejects revocations."""
    tm = TokenManager(default_ttl_seconds=0.1)  # 100 ms TTL

    token = tm.issue_token("usr_sec_1", "alice")
    assert tm.validate_token(token) is not None

    # 1. Forged token rejected
    forged_token = token[:-4] + "ABCD"
    assert tm.validate_token(forged_token) is None
    assert tm.validate_token("not-a-real-token") is None

    # 2. Revoked token rejected
    tm.revoke_token(token)
    assert tm.validate_token(token) is None

    # 3. Expired token rejected
    token2 = tm.issue_token("usr_sec_2", "bob", ttl_seconds=0.05)
    time.sleep(0.07)
    assert tm.validate_token(token2) is None
