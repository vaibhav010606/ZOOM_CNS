"""
Participant Data Model
Tracks real-time session attributes, audio/video device mute states, and UDP endpoint mappings.
"""

import time
from typing import Optional, Tuple


class Participant:
    """Represents an active participant in an in-memory meeting room."""

    def __init__(
        self,
        user_id: str,
        username: str,
        session_id: str,
        is_host: bool = False,
    ):
        self.user_id = user_id
        self.username = username
        self.session_id = session_id
        self.is_host = is_host
        self.numeric_id = None
        self.media_public_key: Optional[bytes] = None
        self.audio_muted = False
        self.video_muted = False
        self.screen_sharing = False
        self.joined_at = time.time()

        # UDP reflexive media address (discovered when client registers UDP endpoint)
        self.udp_address: Optional[Tuple[str, int]] = None

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "numeric_id": self.numeric_id,
            "username": self.username,
            "is_host": self.is_host,
            "audio_muted": self.audio_muted,
            "video_muted": self.video_muted,
            "screen_sharing": self.screen_sharing,
            "joined_at": self.joined_at,
            "has_udp_registered": self.udp_address is not None,
        }
