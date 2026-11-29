"""
Video Frame Decoder
Decodes a JPEG byte-string into a NumPy ndarray (BGR, uint8).

This is intentionally a thin wrapper around cv2.imdecode so the rest of
the pipeline never imports cv2 directly — making it easy to swap in a
different decoder (e.g. turbojpeg) later without touching the assembler
or the UDP client.
"""

import logging
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger("video_decoder")


def decode_frame(jpeg_bytes: bytes) -> Optional[np.ndarray]:
    """
    Decode *jpeg_bytes* into an OpenCV-compatible BGR NumPy array.

    Parameters
    ----------
    jpeg_bytes:
        Raw JPEG data as received from the network (after reassembly and
        AES-256-GCM decryption).

    Returns
    -------
    np.ndarray or None
        BGR image array with shape ``(height, width, 3)`` and dtype
        ``uint8`` if decoding succeeded, or ``None`` if the bytes are
        corrupt / not a valid JPEG.
    """
    if not jpeg_bytes:
        logger.debug("[VideoDecoder] decode_frame() received empty bytes – returning None")
        return None

    # np.frombuffer creates a 1-D uint8 array without copying the bytes
    buf = np.frombuffer(jpeg_bytes, dtype=np.uint8)

    # cv2.imdecode returns None on failure rather than raising an exception
    frame = cv2.imdecode(buf, cv2.IMREAD_COLOR)

    if frame is None:
        logger.warning(
            f"[VideoDecoder] cv2.imdecode failed on {len(jpeg_bytes)}-byte payload "
            f"(first 4 bytes: {jpeg_bytes[:4].hex()})"
        )

    return frame


def encode_frame(
    frame: np.ndarray,
    quality: int = 60,
) -> Optional[bytes]:
    """
    Encode a BGR NumPy array back to JPEG bytes.

    Provided as a convenience for tests and the screen-sharing path where
    frames originate as NumPy arrays (not from a VideoCapture callback).

    Parameters
    ----------
    frame:
        BGR image array with shape ``(H, W, 3)`` and dtype ``uint8``.
    quality:
        JPEG quality 0-100.  Lower values produce smaller byte strings.

    Returns
    -------
    bytes or None
    """
    if frame is None or frame.size == 0:
        return None

    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        logger.warning("[VideoDecoder] cv2.imencode failed")
        return None

    return buf.tobytes()
