"""
Unit & Integration Tests for Real-Time Audio Pipeline
Verifies:
1. G.711 mu-law compression ratio (50% reduction, exactly 960 bytes per 20 ms @ 48 kHz).
2. Codec fidelity and waveform reconstruction (>0.99 correlation).
3. Jitter buffer in-order retrieval, out-of-order reassembly, and Packet Loss Concealment (PLC).
4. End-to-end two-user encrypted audio call through the UDP Media Relay.
5. Microphone mute and unmute behavior.
"""

import asyncio
import os
import numpy as np
import pytest
from client_agent.media.audio_codec import AudioCodec
from client_agent.media.jitter_buffer import JitterBuffer
from client_agent.media.audio_capture import AudioCapture
from client_agent.media.audio_playback import AudioPlayback
from client_agent.security.crypto_engine import MediaCryptoEngine
from server.media.udp_relay import UDPRelayServer
from client_agent.media.udp_client import AsyncUDPClient
from shared.constants import STREAM_TYPE_AUDIO


def test_mulaw_codec_compression_and_fidelity():
    """Verify that G.711 mu-law compresses 16-bit PCM by 50% with high fidelity."""
    sample_rate = 48000
    duration_s = 0.02  # 20 ms
    samples_count = int(sample_rate * duration_s)  # 960 samples

    # Generate 440 Hz test tone in int16 PCM
    t = np.linspace(0, duration_s, samples_count, endpoint=False)
    raw_pcm = (np.sin(2 * np.pi * 440.0 * t) * 28000.0).astype(np.int16).tobytes()

    # 1. Size check
    assert len(raw_pcm) == 1920  # 960 samples * 2 bytes = 1920 bytes
    compressed = AudioCodec.pcm_to_mulaw(raw_pcm)
    assert len(compressed) == 960  # Exactly 960 bytes (fits MTU budget!)

    # 2. Decompression & Fidelity check
    reconstructed_pcm = AudioCodec.mulaw_to_pcm(compressed)
    assert len(reconstructed_pcm) == 1920

    orig_arr = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32)
    recon_arr = np.frombuffer(reconstructed_pcm, dtype=np.int16).astype(np.float32)

    # Correlation coefficient must exceed 0.99 for voice clarity
    correlation = np.corrcoef(orig_arr, recon_arr)[0, 1]
    assert correlation > 0.99


def test_jitter_buffer_ordering_and_plc():
    """Verify in-order delivery, out-of-order packet reordering, and loss concealment."""
    jb = JitterBuffer(frame_duration_ms=20, sample_rate=48000, target_delay_frames=2)

    frame_size = 960 * 2
    f0 = (np.ones(960, dtype=np.int16) * 1000).tobytes()
    f1 = (np.ones(960, dtype=np.int16) * 2000).tobytes()
    f2 = (np.ones(960, dtype=np.int16) * 3000).tobytes()

    # 1. Out-of-order arrivals: arrives f0, f2, f1
    jb.push(seq=0, pcm_data=f0)
    jb.push(seq=2, pcm_data=f2)
    jb.push(seq=1, pcm_data=f1)

    # Playout must yield frames in sequential order: 0, 1, 2
    out0 = jb.get_frame()
    out1 = jb.get_frame()
    out2 = jb.get_frame()

    assert out0 == f0
    assert out1 == f1
    assert out2 == f2

    # 2. Test Packet Loss Concealment (PLC)
    # Suppose seq 3 is lost, and only seq 4 arrives
    f4 = (np.ones(960, dtype=np.int16) * 4000).tobytes()
    jb.push(seq=4, pcm_data=f4)

    # When requesting frame for seq 3 (which was not pushed):
    # Jitter buffer should generate a decayed concealment frame of f2
    plc_frame = jb.get_frame()
    plc_arr = np.frombuffer(plc_frame, dtype=np.int16)
    expected_decayed = int(3000 * 0.5)  # 50% decay of f2
    assert np.allclose(plc_arr, expected_decayed, atol=2)
    assert jb.total_frames_concealed == 1

    # Next call should play the arrived frame 4
    out4 = jb.get_frame()
    assert out4 == f4


@pytest.mark.asyncio
async def test_two_user_encrypted_audio_call():
    """
    Simulates a live two-user encrypted audio call over the UDP Relay:
    1. Spawns UDPRelayServer.
    2. Client 1 (Alice) captures synthetic 440 Hz audio frames.
    3. Alice encrypts frames under shared Room Media Key and transmits via UDP.
    4. UDP Relay routes opaque datagrams to Client 2 (Bob).
    5. Bob receives, verifies AAD, decrypts, and buffers into AudioPlayback.
    6. Mute test: Alice mutes -> Bob receives silence frames.
    """
    relay = UDPRelayServer(host="127.0.0.1", port=0)
    await relay.start()
    relay_port = relay.transport.get_extra_info("sockname")[1]

    # Shared Room Media Key
    room_key = os.urandom(32)

    c1_crypto = MediaCryptoEngine(sender_id=1, room_key=room_key)
    c2_crypto = MediaCryptoEngine(sender_id=2, room_key=room_key)

    c1 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=301, sender_id=1, crypto_engine=c1_crypto)
    c2 = AsyncUDPClient(relay_host="127.0.0.1", relay_port=relay_port, room_id=301, sender_id=2, crypto_engine=c2_crypto)

    playback_bob = AudioPlayback()
    # Connect Bob's stream listener to his playback buffer
    c2.register_stream_listener(
        STREAM_TYPE_AUDIO,
        lambda h, p: playback_bob.push_encoded_frame(h["sequence_number"], p)
    )

    await c1.start()
    await c2.start()

    try:
        assert await c1.register_with_relay() is True
        assert await c2.register_with_relay() is True

        # Alice captures audio frames and transmits
        frames_sent = 0
        def on_alice_audio(encoded_chunk: bytes):
            nonlocal frames_sent
            c1.send_media(stream_type=STREAM_TYPE_AUDIO, payload=encoded_chunk, frame_id=frames_sent)
            frames_sent += 1

        capture_alice = AudioCapture(on_frame_callback=on_alice_audio)
        # Use synthetic test mode (440 Hz tone)
        capture_alice.start(use_synthetic=True)

        # Allow 5 audio frames (100 ms) to transmit and arrive
        await asyncio.sleep(0.12)
        capture_alice.stop()

        assert frames_sent >= 4
        # Verify Bob received the audio frames in his Jitter Buffer
        assert len(playback_bob.jitter_buffer._buffer) >= 2 or playback_bob.jitter_buffer.total_frames_played > 0

        # Pull a frame from Bob's jitter buffer and verify audio amplitude
        decoded_frame = playback_bob.jitter_buffer.get_frame()
        samples = np.frombuffer(decoded_frame, dtype=np.int16)
        max_amplitude = np.max(np.abs(samples))
        assert max_amplitude > 5000  # Strong non-silent audio signal received!

        # 2. Test Muting
        capture_alice.mute()
        assert capture_alice.is_muted is True
        muted_sent = []
        capture_alice.set_callback(lambda chunk: muted_sent.append(chunk))
        capture_alice.start(use_synthetic=True)
        await asyncio.sleep(0.06)
        capture_alice.stop()

        assert len(muted_sent) >= 2
        # Verify muted frames are zero-energy mu-law silence (0x80)
        assert muted_sent[0] == b"\x80" * 960

    finally:
        capture_alice.stop()
        c1.close()
        c2.close()
        playback_bob.stop()
        relay.close()
        await asyncio.sleep(0.02)
