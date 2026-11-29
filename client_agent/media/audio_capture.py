"""
Real-Time Audio Capture Engine
Captures microphone audio in 20 ms blocks (960 samples @ 48 kHz mono 16-bit PCM),
encodes it with G.711 mu-law, and passes it to the transmission pipeline.
Provides hardware device discovery, mute/unmute control, and a synthetic tone fallback
for automated testing and headless environments.
"""

import logging
import threading
import time
from typing import Callable, Optional
import numpy as np
from client_agent.media.audio_codec import AudioCodec

logger = logging.getLogger("audio_capture")


class AudioCapture:
    """
    Captures live microphone input or generates synthetic audio.
    """

    def __init__(
        self,
        sample_rate: int = 48000,
        frame_duration_ms: int = 20,
        device_index: Optional[int] = None,
        on_frame_callback: Optional[Callable[[bytes], None]] = None,
    ):
        self.sample_rate = sample_rate
        self.frame_duration_ms = frame_duration_ms
        self.samples_per_frame = int(sample_rate * (frame_duration_ms / 1000.0))
        self.device_index = device_index
        self.on_frame_callback = on_frame_callback

        self.is_muted = False
        self.is_running = False
        self._stream = None
        self._mock_thread: Optional[threading.Thread] = None
        self._has_sounddevice = False

        try:
            import sounddevice as sd
            self._sd = sd
            self._has_sounddevice = True
        except ImportError:
            self._sd = None
            logger.warning("[!] sounddevice not installed; using synthetic audio mode.")

    def set_callback(self, callback: Callable[[bytes], None]) -> None:
        self.on_frame_callback = callback

    def mute(self) -> None:
        self.is_muted = True
        logger.info("[*] Microphone MUTED")

    def unmute(self) -> None:
        self.is_muted = False
        logger.info("[*] Microphone UNMUTED")

    def toggle_mute(self) -> bool:
        self.is_muted = not self.is_muted
        return self.is_muted

    def start(self, use_synthetic: bool = False) -> None:
        """Starts real-time audio capture."""
        if self.is_running:
            return
        self.is_running = True

        if not self._has_sounddevice or use_synthetic:
            self._start_synthetic_capture()
            return

        try:
            def audio_callback(indata, frames, time_info, status):
                if status:
                    logger.debug(f"[!] Audio input status: {status}")
                if not self.is_running or not self.on_frame_callback:
                    return

                if self.is_muted:
                    # When muted, transmit zero-energy silence
                    silence = b"\x80" * self.samples_per_frame  # mu-law zero = 0x80
                    self.on_frame_callback(silence)
                    return

                # Convert float32 [-1.0, 1.0] from sounddevice to int16 PCM bytes
                pcm_data = (indata * 32767.0).astype(np.int16).tobytes()
                # Encode to 8-bit mu-law (960 bytes)
                encoded = AudioCodec.pcm_to_mulaw(pcm_data)
                self.on_frame_callback(encoded)

            self._stream = self._sd.InputStream(
                samplerate=self.sample_rate,
                blocksize=self.samples_per_frame,
                channels=1,
                dtype="float32",
                device=self.device_index,
                callback=audio_callback,
            )
            self._stream.start()
            logger.info(f"[+] SoundDevice InputStream started ({self.sample_rate} Hz, {self.samples_per_frame} samples/frame)")
        except Exception as e:
            logger.warning(f"[!] Failed to open sounddevice input ({e}); falling back to synthetic capture.")
            self._start_synthetic_capture()

    def _start_synthetic_capture(self) -> None:
        """Generates continuous 440 Hz test tone in 20 ms frames for testing."""
        self._mock_thread = threading.Thread(target=self._synthetic_loop, daemon=True)
        self._mock_thread.start()
        logger.info("[+] Synthetic Audio Capture thread started.")

    def _synthetic_loop(self) -> None:
        t = 0.0
        dt = 1.0 / self.sample_rate
        freq = 440.0  # Concert A

        while self.is_running:
            start_time = time.time()

            if self.is_muted:
                silence = b"\x80" * self.samples_per_frame
                if self.on_frame_callback:
                    self.on_frame_callback(silence)
            else:
                # Generate sine wave frame
                time_indices = t + np.arange(self.samples_per_frame) * dt
                samples = (np.sin(2 * np.pi * freq * time_indices) * 30000.0).astype(np.int16)
                t += self.samples_per_frame * dt
                encoded = AudioCodec.pcm_to_mulaw(samples.tobytes())
                if self.on_frame_callback:
                    self.on_frame_callback(encoded)

            elapsed = time.time() - start_time
            sleep_time = (self.frame_duration_ms / 1000.0) - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def pause(self) -> None:
        self.is_muted = True

    def resume(self) -> None:
        self.is_muted = False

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
        logger.info("[*] Audio Capture stopped.")
