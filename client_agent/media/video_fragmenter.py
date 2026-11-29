"""
Application-Layer Video Frame Fragmenter
Splits a JPEG byte-string into UDP-sized fragments so each datagram
stays within our MAX_MEDIA_PAYLOAD_SIZE (1144 bytes) limit.

Why application-layer fragmentation?
--------------------------------------
IP-layer fragmentation (allowing datagrams >MTU) is unreliable:
  - Intermediate firewalls and NATs often drop fragments silently.
  - A single lost IP fragment makes the entire datagram unrecoverable.
  - There is no timeout-and-retry mechanism at the IP layer for UDP.

By fragmenting at the application layer we:
  1. Control the maximum size of every UDP datagram we send.
  2. Carry reassembly metadata (frame_id, fragment_index, total_fragments)
     in the binary header fields we already defined.
  3. Tolerate partial delivery gracefully (FrameAssembler just discards
     any incomplete frame after a timeout, then renders the next good one).

Fragment header fields used:
  frame_id         – monotonic counter per sender; ties fragments together
  fragment_index   – zero-based position of this chunk within the frame
  total_fragments  – total number of chunks the frame was split into

Maximum fragment count: 65 535 (uint16) which at 1144 bytes/fragment
  covers JPEG frames up to ~74 MB – far beyond any realistic webcam frame.
"""

import math
from dataclasses import dataclass
from typing import List

from shared.constants import MAX_MEDIA_PAYLOAD_SIZE, STREAM_TYPE_VIDEO


@dataclass
class FragmentInfo:
    """
    All fields needed to construct one UDP media packet for a video fragment.

    These are passed directly to AsyncUDPClient.send_media() so the caller
    does not need to re-derive any values from the raw JPEG bytes.
    """
    frame_id: int         # Which JPEG picture does this fragment belong to?
    fragment_index: int   # Zero-based index of this chunk (0 … total_fragments-1)
    total_fragments: int  # How many chunks the full frame was split into
    stream_type: int      # Always STREAM_TYPE_VIDEO (or STREAM_TYPE_SCREEN)
    payload: bytes        # Raw (unencrypted) fragment bytes ≤ MAX_MEDIA_PAYLOAD_SIZE


def fragment_frame(
    jpeg_bytes: bytes,
    frame_id: int,
    stream_type: int = STREAM_TYPE_VIDEO,
    max_payload: int = MAX_MEDIA_PAYLOAD_SIZE,
) -> List[FragmentInfo]:
    """
    Split *jpeg_bytes* into a list of :class:`FragmentInfo` objects.

    Parameters
    ----------
    jpeg_bytes:
        Raw JPEG data as produced by cv2.imencode or similar.
    frame_id:
        Monotonically increasing identifier for this frame (uint32 on-wire).
        The caller is responsible for incrementing it between frames.
    stream_type:
        ``STREAM_TYPE_VIDEO`` (0x02) or ``STREAM_TYPE_SCREEN`` (0x03).
        Defaults to VIDEO.
    max_payload:
        Maximum plaintext payload bytes per fragment.
        Defaults to ``MAX_MEDIA_PAYLOAD_SIZE`` (1144 bytes).

    Returns
    -------
    List[FragmentInfo]
        One :class:`FragmentInfo` per fragment, in order (index 0 first).

    Raises
    ------
    ValueError
        If *jpeg_bytes* is empty or *max_payload* < 1.
    """
    if not jpeg_bytes:
        raise ValueError("jpeg_bytes must not be empty")
    if max_payload < 1:
        raise ValueError(f"max_payload must be ≥ 1, got {max_payload}")

    total_bytes = len(jpeg_bytes)
    total_fragments = math.ceil(total_bytes / max_payload)

    # Sanity guard: uint16 field can hold at most 65535 fragments
    if total_fragments > 0xFFFF:
        raise ValueError(
            f"Frame too large: {total_bytes} bytes → {total_fragments} fragments "
            f"which exceeds the uint16 maximum of 65535"
        )

    fragments: List[FragmentInfo] = []
    for idx in range(total_fragments):
        start = idx * max_payload
        end = min(start + max_payload, total_bytes)
        chunk = jpeg_bytes[start:end]

        fragments.append(
            FragmentInfo(
                frame_id=frame_id,
                fragment_index=idx,
                total_fragments=total_fragments,
                stream_type=stream_type,
                payload=chunk,
            )
        )

    return fragments
