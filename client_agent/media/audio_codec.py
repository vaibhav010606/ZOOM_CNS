"""
Audio Compression & Decompression Codec (G.711 mu-law & PCM16)
Compresses 16-bit linear PCM audio into 8-bit ITU-T G.711 mu-law samples.
At 48 kHz mono: 20 ms frame = 960 samples * 1 byte = 960 bytes,
fitting perfectly into our 1144-byte application MTU limit without fragmentation.
Implemented with pure NumPy vectorization for high performance and zero external C deps.
"""

import numpy as np


class AudioCodec:
    """
    Encodes and decodes 16-bit linear PCM audio to/from 8-bit G.711 mu-law.
    """

    MU = 255

    @classmethod
    def pcm_to_mulaw(cls, pcm_data: bytes) -> bytes:
        """
        Converts 16-bit signed integer PCM bytes to 8-bit mu-law bytes.
        """
        # Convert raw bytes to int16 array
        samples = np.frombuffer(pcm_data, dtype=np.int16).astype(np.float32)

        # Normalize to [-1.0, 1.0]
        normalized = samples / 32768.0

        # Apply mu-law compression: sgn(x) * ln(1 + mu*|x|) / ln(1 + mu)
        sign = np.sign(normalized)
        magnitude = np.abs(normalized)
        compressed = sign * (np.log1p(cls.MU * magnitude) / np.log1p(cls.MU))

        # Quantize to 8-bit unsigned integer [0, 255]
        quantized = np.clip((compressed * 127.0) + 128.0, 0, 255).astype(np.uint8)
        return quantized.tobytes()

    @classmethod
    def mulaw_to_pcm(cls, mulaw_data: bytes) -> bytes:
        """
        Converts 8-bit mu-law bytes back to 16-bit linear PCM bytes.
        """
        quantized = np.frombuffer(mulaw_data, dtype=np.uint8).astype(np.float32)

        # Dequantize from [0, 255] to [-1.0, 1.0]
        normalized = (quantized - 128.0) / 127.0
        normalized = np.clip(normalized, -1.0, 1.0)

        # Invert mu-law: sgn(y) * (1/mu) * ((1 + mu)^|y| - 1)
        sign = np.sign(normalized)
        magnitude = np.abs(normalized)
        expanded = sign * (1.0 / cls.MU) * (np.power(1.0 + cls.MU, magnitude) - 1.0)

        # Scale to 16-bit signed integer
        pcm_samples = np.clip(expanded * 32767.0, -32768, 32767).astype(np.int16)
        return pcm_samples.tobytes()
