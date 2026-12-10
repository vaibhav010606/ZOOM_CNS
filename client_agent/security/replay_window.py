"""
Anti-Replay Sliding Window Engine
Implements an RFC 6479 / IPsec-style 64-packet bitmask sliding window to detect
and drop duplicate, stale, or replayed UDP packets in real time.
"""

from shared.constants import REPLAY_WINDOW_SIZE


class ReplayWindow:
    """
    Tracks received sequence numbers per media stream.
    Rejects:
    1. Packets older than the sliding window boundary (max_seq - window_size).
    2. Replayed/duplicate packets already marked in the bitmask.
    Accepts:
    1. Strictly newer sequence numbers (advancing the window).
    2. Valid out-of-order packets falling within the active window.
    """

    def __init__(self, window_size: int = REPLAY_WINDOW_SIZE):
        self.window_size = window_size
        self.max_seq: int = -1
        self.bitmap: int = 0  # 64-bit integer bitmask

    def is_valid(self, seq: int) -> bool:
        """
        Checks whether *seq* would be accepted without mutating the window state.
        Allows checking replay bounds prior to AEAD verification and committing
        only after authentication succeeds.
        """
        if seq < 0:
            return False
        if self.max_seq == -1 or seq > self.max_seq:
            return True
        diff = self.max_seq - seq
        if diff >= self.window_size:
            return False
        return (self.bitmap & (1 << diff)) == 0

    def check_and_update(self, seq: int) -> bool:
        """
        Validates the sequence number against the sliding window.
        If valid and new, updates the internal window state and returns True.
        If replayed, duplicate, or stale, returns False.
        """
        if seq < 0:
            return False

        # First packet initialization
        if self.max_seq == -1:
            self.max_seq = seq
            self.bitmap = 1
            return True

        # Case 1: Newer packet arriving (seq > max_seq)
        if seq > self.max_seq:
            diff = seq - self.max_seq
            if diff >= self.window_size:
                # Sequence jumped past the entire window; reset bitmap
                self.bitmap = 1
            else:
                # Shift bitmap left by diff and set bit 0
                self.bitmap = ((self.bitmap << diff) | 1) & ((1 << self.window_size) - 1)
            self.max_seq = seq
            return True

        # Case 2: Stale packet arriving older than window boundary
        diff = self.max_seq - seq
        if diff >= self.window_size:
            return False

        # Case 3: Packet falls within the sliding window
        # Check if bit 'diff' is already set
        mask = 1 << diff
        if self.bitmap & mask:
            # Duplicate / replayed packet! Drop it.
            return False

        # Mark bit in mask as received
        self.bitmap |= mask
        return True

    def reset(self) -> None:
        """Resets the replay window."""
        self.max_seq = -1
        self.bitmap = 0
