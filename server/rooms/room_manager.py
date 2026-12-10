"""
Room Manager
Manages active in-memory rooms, enforces room capacity limits (<= 4 participants),
validates meeting passwords, maintains host privileges, and coordinates lifecycle events.
"""

import logging
import re
import secrets
import time
from typing import Dict, List, Optional, Tuple
from shared.constants import MAX_ROOM_PARTICIPANTS
from server.rooms.participant import Participant
from server.security.auth import hash_password, verify_password

_ROOM_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

logger = logging.getLogger("room_manager")


class RoomError(Exception):
    """Base exception for room errors."""
    pass


class RoomNotFoundError(RoomError):
    pass


class RoomFullError(RoomError):
    pass


class InvalidPasswordError(RoomError):
    pass


class PermissionDeniedError(RoomError):
    pass


class Room:
    """An active conferencing room."""

    def __init__(
        self,
        room_id: str,
        title: str,
        host_user_id: str,
        password_hash: Optional[str] = None,
        max_participants: int = MAX_ROOM_PARTICIPANTS,
        require_approval: bool = False,
        allow_host_controls: bool = True,
    ):
        self.room_id = room_id
        self.title = title
        self.host_user_id = host_user_id
        self.password_hash = password_hash
        self.max_participants = max_participants
        self.require_approval = require_approval
        self.allow_host_controls = allow_host_controls
        self.created_at = time.time()
        self.is_active = True
        self.media_key = secrets.token_bytes(32)
        self.media_epoch = 1
        self.next_sender_id = 1

        # Mapping: user_id -> Participant
        self.participants: Dict[str, Participant] = {}
        # Mapping: session_id -> user_id
        self.session_to_user: Dict[str, str] = {}
        # Mapping: user_id -> pending join metadata when require_approval is True
        self.pending_requests: Dict[str, dict] = {}

    @property
    def participant_count(self) -> int:
        return len(self.participants)

    @property
    def is_full(self) -> bool:
        return len(self.participants) >= self.max_participants

    def verify_password(self, password: Optional[str]) -> bool:
        """Returns True if room is passwordless or password matches."""
        if not self.password_hash:
            return True
        if not password:
            return False
        return verify_password(password, self.password_hash)

    def add_participant(self, participant: Participant) -> None:
        if self.is_full:
            raise RoomFullError(f"Room {self.room_id} has reached capacity of {self.max_participants}")
        participant.numeric_id = self.next_sender_id
        self.next_sender_id += 1
        self.participants[participant.user_id] = participant
        self.session_to_user[participant.session_id] = participant.user_id

    def remove_participant_by_session(self, session_id: str) -> Optional[Participant]:
        user_id = self.session_to_user.pop(session_id, None)
        if user_id:
            return self.participants.pop(user_id, None)
        return None

    def remove_participant_by_user_id(self, user_id: str) -> Optional[Participant]:
        p = self.participants.pop(user_id, None)
        if p:
            self.session_to_user.pop(p.session_id, None)
        return p

    def get_participant_by_session(self, session_id: str) -> Optional[Participant]:
        user_id = self.session_to_user.get(session_id)
        if user_id:
            return self.participants.get(user_id)
        return None

    def get_participants_list(self) -> List[dict]:
        return [p.to_dict() for p in self.participants.values()]

    def get_pending_list(self) -> List[dict]:
        return [
            {"user_id": req["user_id"], "username": req["username"]}
            for req in self.pending_requests.values()
        ]

    def to_dict(self) -> dict:
        return {
            "room_id": self.room_id,
            "title": self.title,
            "host_user_id": self.host_user_id,
            "participant_count": self.participant_count,
            "max_participants": self.max_participants,
            "has_password": self.password_hash is not None,
            "require_approval": self.require_approval,
            "allow_host_controls": self.allow_host_controls,
            "is_active": self.is_active,
            "participants": self.get_participants_list(),
        }


class RoomManager:
    """Central registry and lifecycle coordinator for active rooms."""

    def __init__(self):
        self._rooms: Dict[str, Room] = {}

    def create_room(
        self,
        title: str,
        host_user_id: str,
        password: Optional[str] = None,
        custom_room_id: Optional[str] = None,
        require_approval: bool = False,
        max_participants: int = MAX_ROOM_PARTICIPANTS,
        allow_host_controls: bool = True,
    ) -> Room:
        """Creates a new active room with bounded capacity and host options."""
        clean_custom_id = custom_room_id.strip() if isinstance(custom_room_id, str) else ""
        if clean_custom_id:
            if not _ROOM_ID_PATTERN.fullmatch(clean_custom_id):
                raise RoomError("Meeting code can only contain letters, numbers, hyphens, and underscores (max 64)")
            if clean_custom_id in self._rooms and self._rooms[clean_custom_id].is_active:
                raise RoomError(f"Meeting code '{clean_custom_id}' is already active")
            room_id = clean_custom_id
        else:
            room_id = f"room-{secrets.token_hex(4)}"

        try:
            limit = int(max_participants)
        except (TypeError, ValueError) as exc:
            raise RoomError(f"Participant limit must be between 1 and {MAX_ROOM_PARTICIPANTS}") from exc
        if limit < 1 or limit > MAX_ROOM_PARTICIPANTS:
            raise RoomError(f"Participant limit must be between 1 and {MAX_ROOM_PARTICIPANTS}")

        pw_hash = hash_password(password) if password else None
        room = Room(
            room_id=room_id,
            title=title,
            host_user_id=host_user_id,
            password_hash=pw_hash,
            max_participants=limit,
            require_approval=require_approval,
            allow_host_controls=bool(allow_host_controls),
        )
        self._rooms[room_id] = room
        logger.info(
            f"[+] Room created: {room_id} ('{title}') by host {host_user_id} "
            f"(limit={limit}, approval={require_approval}, host_controls={bool(allow_host_controls)})"
        )
        return room

    def get_room(self, room_id: str) -> Optional[Room]:
        return self._rooms.get(room_id)

    def validate_join(
        self, room_id: str, password: Optional[str] = None
    ) -> Room:
        """Validates room existence, password, and capacity prior to joining or waiting."""
        room = self.get_room(room_id)
        if not room or not room.is_active:
            raise RoomNotFoundError(f"Meeting room '{room_id}' not found or inactive")

        if not room.verify_password(password):
            raise InvalidPasswordError("Incorrect meeting room password")

        if room.is_full:
            raise RoomFullError(f"Room has reached maximum capacity ({room.max_participants})")

        return room

    def join_room(
        self,
        room_id: str,
        user_id: str,
        username: str,
        session_id: str,
        password: Optional[str] = None,
    ) -> Tuple[Room, Participant]:
        """Validates credentials, room capacity, and joins a participant."""
        room = self.validate_join(room_id, password=password)

        is_host = (user_id == room.host_user_id)
        participant = Participant(
            user_id=user_id,
            username=username,
            session_id=session_id,
            is_host=is_host,
        )
        room.add_participant(participant)
        logger.info(f"[+] Participant {username} ({user_id}) joined room {room_id} (Count: {room.participant_count})")
        return room, participant

    def admit_participant(
        self, room: Room, user_id: str, username: str, session_id: str
    ) -> Participant:
        """Admits an approved waiting-room candidate into an active room."""
        if not room.is_active:
            raise RoomNotFoundError(f"Meeting room '{room.room_id}' not found or inactive")
        if room.is_full:
            raise RoomFullError(f"Room has reached maximum capacity ({room.max_participants})")
        participant = Participant(
            user_id=user_id,
            username=username,
            session_id=session_id,
            is_host=(user_id == room.host_user_id),
        )
        room.add_participant(participant)
        logger.info(f"[+] Admitted participant {username} ({user_id}) to room {room.room_id} (Count: {room.participant_count})")
        return participant

    def leave_room(self, session_id: str) -> Optional[Tuple[Room, Participant]]:
        """Removes a participant identified by session_id from their room."""
        for room in self._rooms.values():
            if session_id in room.session_to_user:
                participant = room.remove_participant_by_session(session_id)
                if participant is not None:
                    logger.info(f"[-] Participant {participant.username} left room {room.room_id}")
                    return room, participant
        return None

    def kick_participant(
        self,
        room_id: str,
        requester_user_id: str,
        target_user_id: Optional[str],
        target_numeric_id: Optional[int] = None,
    ) -> Participant:
        """Enforces host-only privilege to remove another user."""
        room = self.get_room(room_id)
        if not room:
            raise RoomNotFoundError("Room not found")

        if requester_user_id != room.host_user_id:
            raise PermissionDeniedError("Only the meeting host can remove participants")
        if not room.allow_host_controls:
            raise PermissionDeniedError("Host controls are disabled for this meeting")

        resolved_user_id = target_user_id if target_user_id in room.participants else None
        if resolved_user_id is None:
            lookup_numeric = target_numeric_id if target_numeric_id is not None else target_user_id
            if lookup_numeric is not None:
                for p in room.participants.values():
                    if str(p.numeric_id) == str(lookup_numeric):
                        resolved_user_id = p.user_id
                        break
        if resolved_user_id is None:
            resolved_user_id = target_user_id

        if resolved_user_id == room.host_user_id:
            raise PermissionDeniedError("Host cannot kick themselves")

        target = room.remove_participant_by_user_id(resolved_user_id) if resolved_user_id else None
        if not target:
            raise RoomError(f"Participant {target_user_id or target_numeric_id} is not in room {room_id}")

        logger.info(f"[*] Host {requester_user_id} kicked {resolved_user_id} from {room_id}")
        return target

    def end_room(self, room_id: str, requester_user_id: str) -> Room:
        """Enforces host-only privilege to terminate the entire room."""
        room = self.get_room(room_id)
        if not room:
            raise RoomNotFoundError("Room not found")

        if requester_user_id != room.host_user_id:
            raise PermissionDeniedError("Only the meeting host can end the meeting")
        if not room.allow_host_controls:
            raise PermissionDeniedError("Host controls are disabled for this meeting")

        room.is_active = False
        self._rooms.pop(room_id, None)
        logger.info(f"[*] Meeting room {room_id} ended by host {requester_user_id}")
        return room
