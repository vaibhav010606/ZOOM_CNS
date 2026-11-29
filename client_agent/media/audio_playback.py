"""
Real-Time Audio Playback Engine
Feeds decompressed audio from a JitterBuffer to the soundcard output stream.
Provides underflow protection, volume scaling, and headless/mock buffer recording for tests.
"""

import logging
import threading
import time
from typing import List, Optional
import numpy as np
from client_agent.media.audio_codec import AudioCodec
from client_agent.media.jitter_buffer import JitterBuffer

logger = logging.getLogger("audio_playback")


class AudioPlayback:
    """
    Renders incoming audio packets through the sound card or records into a playback buffer.
    """

    def __init__(
        self,
        sample_rate: int = 48000,
        frame_duration_ms: int = 20,
        device_index: Optional[int] = None,
        jitter_buffer: Optional[JitterBuffer] = None,
    ):
        self.sample_rate = sample_rate
        self.frame_duration_ms = frame_duration_ms
        self.samples_per_frame = int(sample_rate * (frame_duration_ms / 1000.0))
        self.device_index = device_index
        self.jitter_buffer = jitter_buffer or JitterBuffer(
            frame_duration_ms=frame_duration_ms, sample_rate=sample_rate
        )

        self.is_running = False
        self._stream = None
        self._mock_thread: Optional[threading.Thread] = None
        self.recorded_pcm_frames: List[bytes] = []

        try:
            import sounddevice as sd
            self._sd = sd
            self._has_sounddevice = True
        except ImportError:
            self._sd = None
            self._has_sounddevice = False

    def push_encoded_frame(self, seq: int, encoded_frame: bytes) -> None:
        """Decodes mu-law audio frame to 16-bit linear PCM and enqueues into Jitter Buffer."""
        pcm = AudioCodec.mulaw_to_pcm(encoded_frame)
        self.jitter_buffer.push(seq, pcm)

    def start(self, use_mock_playback: bool = False) -> None:
        """Starts real-time audio playback stream."""
        if self.is_running:
            return
        self.is_running = True
        self.recorded_pcm_frames.clear()

        if not self._has_sounddevice or use_mock_playback:
            self._start_mock_playback()
            return

        try:
            def audio_callback(outdata, frames, time_info, status):
                if status:
                    logger.debug(f"[!] Audio output status: {status}")
                if not self.is_running:
                    outdata.fill(0)
                    return

                # Pull next frame from Jitter Buffer (with automatic PLC if dropped)
                pcm_frame = self.jitter_buffer.get_frame()
                samples = np.frombuffer(pcm_frame, dtype=np.int16).astype(np.float32) / 32768.0
                outdata[:] = samples.reshape(-1, 1)

            self._stream = self._sd.OutputStream(
                samplerate=self.sample_rate,
                blocksize=self.samples_per_frame,
                channels=1,
                dtype="float32",
                device=self.device_index,
                callback=audio_callback,
            )
            self._stream.start()
            logger.info(f"[+] SoundDevice OutputStream started ({self.sample_rate} Hz)")
        except Exception as e:
            logger.warning(f"[!] Failed to open sounddevice output ({e}); using mock playback buffer.")
            self._start_mock_playback()

    def _start_mock_playback(self) -> None:
        """Pulls from JitterBuffer at 20 ms cadence and stores into recorded_pcm_frames for testing."""
        self._mock_thread = threading.Thread(target=self._mock_playback_loop, daemon=True)
        self._mock_thread.start()

    def _mock_playback_loop(self) -> None:
        while self.is_running:
            start_time = time.time()
            pcm_frame = self.jitter_buffer.get_frame()
            self.recorded_pcm_frames.append(pcm_frame)

            elapsed = time.time() - start_time
            sleep_time = (self.frame_duration_ms / 1000.0) - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def stop(self) -> None:
        self.is_running = False
        if self._stream:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._mock_thread:
            self._mock_thread.join(timeout=0.5)
            self._mock_thread = None
        logger.info("[*] Audio Playback stopped.")
