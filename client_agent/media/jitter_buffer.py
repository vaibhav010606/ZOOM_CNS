"""
Adaptive Real-Time Audio Jitter Buffer & Packet Loss Concealment (PLC)
Buffers incoming audio packets, compensates for network delay variations (jitter),
reorders out-of-order UDP datagrams, and applies Packet Loss Concealment (PLC)
when packets are lost to avoid speaker glitching.
"""

import time
from typing import Dict, Optional
import numpy as np


class JitterBuffer:
    """
    Fixed/Adaptive low-latency audio jitter buffer.
    Target buffering: 2 to 3 frames (40 ms to 60 ms) to keep interactive latency low.
    """

    def __init__(
        self,
        frame_duration_ms: int = 20,
        sample_rate: int = 48000,
        target_delay_frames: int = 2,
    ):
        self.frame_duration_ms = frame_duration_ms
        self.sample_rate = sample_rate
        self.target_delay_frames = target_delay_frames
        self.samples_per_frame = int(sample_rate * (frame_duration_ms / 1000.0))
        self.bytes_per_pcm_frame = self.samples_per_frame * 2  # 16-bit = 2 bytes/sample

        # Buffer: sequence_number -> pcm_bytes
        self._buffer: Dict[int, bytes] = {}
        self._next_playout_seq: Optional[int] = None
        self._last_played_frame: Optional[bytes] = None
        self._initial_buffering = True

        # Metrics
        self.total_frames_played = 0
        self.total_frames_concealed = 0

    def push(self, seq: int, pcm_data: bytes) -> None:
        """Pushes a decrypted, decoded PCM audio frame into the jitter buffer."""
        self._buffer[seq] = pcm_data

        if self._next_playout_seq is None:
            self._next_playout_seq = seq

    def get_frame(self) -> bytes:
        """
        Retrieves the next consecutive PCM frame for playout.
        If the target packet is missing due to network loss, generates a
        Packet Loss Concealment (PLC) frame (decayed previous frame or silence).
        """
        if self._next_playout_seq is None:
            return self._generate_silence()

        # Check if we are still filling initial buffer
        if self._initial_buffering:
            if len(self._buffer) < self.target_delay_frames:
                return self._generate_silence()
            self._initial_buffering = False

        seq = self._next_playout_seq
        self._next_playout_seq = (seq + 1) & 0xFFFFFFFF

        if seq in self._buffer:
            # Desired frame is available in buffer
            frame = self._buffer.pop(seq)
            self._last_played_frame = frame
            self.total_frames_played += 1
            # Discard any older stale frames remaining in buffer
            self._prune_stale_frames(seq)
            return frame

        # Desired frame is MISSING: invoke Packet Loss Concealment (PLC)
        self.total_frames_concealed += 1
        return self._conceal_loss()

    def _conceal_loss(self) -> bytes:
        """
        Generates a concealment frame: decays the amplitude of the last valid frame
        by 50% to prevent audible audio clicks or harsh glitching.
        """
        if self._last_played_frame is None:
            return self._generate_silence()

        # Decay previous audio frame by 50%
        samples = np.frombuffer(self._last_played_frame, dtype=np.int16).astype(np.float32)
        decayed = (samples * 0.5).astype(np.int16)
        concealment = decayed.tobytes()
        self._last_played_frame = concealment
        return concealment

    def _generate_silence(self) -> bytes:
        """Generates a block of digital silence (zeroes)."""
        return b"\x00" * self.bytes_per_pcm_frame

    def _prune_stale_frames(self, current_seq: int) -> None:
        """Discards frames older than the current playout point."""
        stale_seqs = [s for s in self._buffer.keys() if (current_seq - s) % 0xFFFFFFFF < 1000 and s < current_seq]
        for s in stale_seqs:
            del self._buffer[s]

    def reset(self) -> None:
        self._buffer.clear()
        self._next_playout_seq = None
        self._last_played_frame = None
        self._initial_buffering = True
