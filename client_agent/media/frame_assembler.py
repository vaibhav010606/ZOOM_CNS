"""
Video Frame Reassembler
Collects individual UDP fragments and reconstructs complete JPEG frames.

Design goals
------------
1. **Bounded memory**: Each sender may have at most ``MAX_PENDING_FRAMES``
   incomplete frames buffered.  When the limit is exceeded, the oldest
   pending frame is evicted (video prefers low latency over completeness).

2. **Stale frame expiry**: UDP delivers no guarantees.  If a fragment is
   lost, the frame will never complete.  Frames older than ``FRAME_TIMEOUT_S``
   are discarded so memory does not grow without bound and so the caller is
   notified of the loss via the optional ``on_frame_expired`` callback.

3. **Out-of-order tolerance**: Fragments may arrive in any order.  The
   assembler stores them by ``fragment_index`` and only emits the frame when
   ALL ``total_fragments`` have been received.

4. **Multiple simultaneous senders**: State is keyed by ``(sender_id, frame_id)``
   so frames from different participants never collide.

Thread-safety
-------------
This class is NOT thread-safe by default.  It is designed to be driven by a
single asyncio callback (the UDP listener).  If you need multi-thread access,
protect instances with an ``asyncio.Lock``.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("frame_assembler")

# How long (seconds) to wait for a frame to become complete before discarding it.
FRAME_TIMEOUT_S: float = 0.200   # 200 ms

# Maximum number of incomplete frames buffered per (sender_id).
# When exceeded, the oldest frame is evicted.
MAX_PENDING_FRAMES: int = 8


@dataclass
class _PendingFrame:
    """Internal state for a partially-received JPEG frame."""
    frame_id: int
    total_fragments: int
    received: int = 0                           # how many fragments arrived so far
    fragments: Dict[int, bytes] = field(default_factory=dict)  # index -> payload bytes
    created_at: float = field(default_factory=time.monotonic)


class FrameAssembler:
    """
    Accumulates UDP video fragments and returns complete JPEG bytes when
    all fragments for a frame have been received.

    Parameters
    ----------
    frame_timeout_s:
        Seconds before an incomplete frame is considered stale and dropped.
    max_pending_frames:
        Maximum incomplete frames buffered per sender.  Exceeding this limit
        evicts the oldest pending frame (the one with the smallest frame_id).
    on_frame_complete:
        Optional callback invoked with ``(sender_id, frame_id, jpeg_bytes)``
        whenever a frame is successfully reassembled.
    on_frame_expired:
        Optional callback invoked with ``(sender_id, frame_id, received, total)``
        whenever a stale incomplete frame is evicted.
    """

    def __init__(
        self,
        frame_timeout_s: float = FRAME_TIMEOUT_S,
        max_pending_frames: int = MAX_PENDING_FRAMES,
        on_frame_complete: Optional[Callable[[int, int, bytes], None]] = None,
        on_frame_expired: Optional[Callable[[int, int, int, int], None]] = None,
    ):
        self.frame_timeout_s = frame_timeout_s
        self.max_pending_frames = max_pending_frames
        self.on_frame_complete = on_frame_complete
        self.on_frame_expired = on_frame_expired

        # State: sender_id -> {frame_id -> _PendingFrame}
        self._pending: Dict[int, Dict[int, _PendingFrame]] = {}

        # Metrics
        self.frames_completed: int = 0
        self.frames_expired: int = 0
        self.fragments_received: int = 0

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def add_fragment(
        self,
        sender_id: int,
        frame_id: int,
        fragment_index: int,
        total_fragments: int,
        payload: bytes,
    ) -> Optional[bytes]:
        """
        Add one fragment.  Returns the complete JPEG bytes if this fragment
        completes the frame, otherwise returns ``None``.

        This also triggers stale-frame cleanup on every call (O(n) over
        pending frames for the sender, bounded by ``max_pending_frames``).

        Parameters
        ----------
        sender_id:
            Numeric sender identifier from the UDP packet header.
        frame_id:
            Frame counter from the UDP packet header.
        fragment_index:
            Zero-based index of this fragment within the frame.
        total_fragments:
            Total number of fragments the frame was split into.
        payload:
            Raw (decrypted) payload bytes for this fragment.

        Returns
        -------
        bytes or None
            Complete JPEG bytes if the frame is now fully assembled,
            else ``None``.
        """
        self.fragments_received += 1

        # Validate inputs before touching state
        if total_fragments < 1 or fragment_index >= total_fragments:
            logger.warning(
                f"[FrameAssembler] Invalid fragment meta: index={fragment_index} "
                f"total={total_fragments} from sender {sender_id}"
            )
            return None

        # Expire stale frames before adding new state
        self._expire_stale(sender_id)

        sender_map = self._pending.setdefault(sender_id, {})

        # Enforce max_pending_frames per sender
        if frame_id not in sender_map and len(sender_map) >= self.max_pending_frames:
            oldest_id = min(sender_map.keys())
            self._evict(sender_id, oldest_id, reason="buffer full")

        # Create or retrieve the pending frame entry
        if frame_id not in sender_map:
            sender_map[frame_id] = _PendingFrame(
                frame_id=frame_id,
                total_fragments=total_fragments,
            )

        pf = sender_map[frame_id]

        # Consistency check: total_fragments must match across all fragments of same frame
        if pf.total_fragments != total_fragments:
            logger.warning(
                f"[FrameAssembler] total_fragments mismatch for frame {frame_id} "
                f"from sender {sender_id}: expected {pf.total_fragments}, got {total_fragments}"
            )
            return None

        # Ignore duplicate fragments (replay protection already handles most)
        if fragment_index in pf.fragments:
            return None

        pf.fragments[fragment_index] = payload
        pf.received += 1

        # Check for frame completion
        if pf.received == pf.total_fragments:
            return self._assemble(sender_id, frame_id, pf)

        return None

    def expire_all_stale(self) -> None:
        """Manually trigger stale-frame cleanup for all senders."""
        for sender_id in list(self._pending.keys()):
            self._expire_stale(sender_id)

    def reset(self) -> None:
        """Clear all buffered state (call on disconnect / room leave)."""
        self._pending.clear()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _expire_stale(self, sender_id: int) -> None:
        """Remove all frames older than ``frame_timeout_s`` for *sender_id*."""
        now = time.monotonic()
        sender_map = self._pending.get(sender_id, {})
        stale_ids = [
            fid for fid, pf in sender_map.items()
            if (now - pf.created_at) > self.frame_timeout_s
        ]
        for fid in stale_ids:
            self._evict(sender_id, fid, reason="timeout")

    def _evict(self, sender_id: int, frame_id: int, reason: str) -> None:
        """Discard a pending frame and invoke the expiry callback."""
        sender_map = self._pending.get(sender_id, {})
        pf = sender_map.pop(frame_id, None)
        if pf is None:
            return

        self.frames_expired += 1
        logger.debug(
            f"[FrameAssembler] Evicted frame {frame_id} from sender {sender_id} "
            f"({pf.received}/{pf.total_fragments} frags, reason={reason})"
        )
        if self.on_frame_expired:
            try:
                self.on_frame_expired(sender_id, frame_id, pf.received, pf.total_fragments)
            except Exception as exc:
                logger.error(f"[FrameAssembler] on_frame_expired callback raised: {exc}")

    def _assemble(self, sender_id: int, frame_id: int, pf: _PendingFrame) -> bytes:
        """Concatenate all ordered fragments and return the complete JPEG."""
        # Fragments must be concatenated in index order (0, 1, 2, …)
        jpeg_bytes = b"".join(pf.fragments[i] for i in range(pf.total_fragments))

        # Clean up state
        self._pending.get(sender_id, {}).pop(frame_id, None)
        self.frames_completed += 1

        elapsed_ms = int((time.monotonic() - pf.created_at) * 1000)
        logger.debug(
            f"[FrameAssembler] Frame {frame_id} from sender {sender_id} assembled: "
            f"{len(jpeg_bytes)} bytes in {elapsed_ms} ms "
            f"({pf.total_fragments} fragments)"
        )

        if self.on_frame_complete:
            try:
                self.on_frame_complete(sender_id, frame_id, jpeg_bytes)
            except Exception as exc:
                logger.error(f"[FrameAssembler] on_frame_complete callback raised: {exc}")

        return jpeg_bytes
