"""
High-Level Client Agent Control Handler
Provides typed async methods for user registration, login, meeting creation,
joining, participant status updates, and host administration.
"""

from typing import Any, Callable, Coroutine, Dict, List, Optional
from client_agent.control.tcp_client import AsyncTCPClient
from shared.messages import (
    create_message,
    MSG_REGISTER,
    MSG_LOGIN,
    MSG_CREATE_ROOM,
    MSG_JOIN_ROOM,
    MSG_LEAVE_ROOM,
    MSG_HOST_KICK,
    MSG_HOST_END_ROOM,
    MSG_HOST_APPROVE_JOIN,
    MSG_CANCEL_JOIN_REQUEST,
    MSG_MUTE_STATE,
    MSG_CHAT,
)


class ClientControlHandler:
    """High-level abstraction for client-side control channel operations."""

    def __init__(self, tcp_client: AsyncTCPClient):
        self.client = tcp_client
        self.user_id: Optional[str] = None
        self.username: Optional[str] = None
        self.session_token: Optional[str] = None
        self.current_room_id: Optional[str] = None
        self.is_host = False

    async def register(self, username: str, password: str) -> dict:
        msg = create_message(
            message_type=MSG_REGISTER,
            sender_id=self.user_id or "anonymous",
            payload={"username": username, "password": password},
        )
        return await self.client.send_and_wait(msg)

    async def login(self, username: str, password: str) -> dict:
        msg = create_message(
            message_type=MSG_LOGIN,
            sender_id="anonymous",
            payload={"username": username, "password": password},
        )
        resp = await self.client.send_and_wait(msg)
        if resp["payload"].get("status") == "OK":
            self.session_token = resp["payload"]["token"]
            self.user_id = resp["payload"]["user_id"]
            self.username = resp["payload"]["username"]
        return resp

    async def create_room(
        self,
        title: str,
        password: Optional[str] = None,
        require_approval: bool = False,
        room_id: Optional[str] = None,
        max_participants: Optional[int] = None,
        allow_host_controls: bool = True,
    ) -> dict:
        payload: Dict[str, Any] = {
            "title": title,
            "password": password,
            "require_approval": bool(require_approval),
            "allow_host_controls": bool(allow_host_controls),
        }
        if room_id:
            payload["room_id"] = str(room_id).strip()
        if max_participants is not None:
            payload["max_participants"] = int(max_participants)
        msg = create_message(
            message_type=MSG_CREATE_ROOM,
            sender_id=self.user_id or "anonymous",
            payload=payload,
        )
        resp = await self.client.send_and_wait(msg)
        if resp["payload"].get("status") == "OK":
            self.is_host = True
        return resp

    async def join_room(
        self, room_id: str, password: Optional[str] = None, *,
        audio_muted: bool = False, video_muted: bool = False,
        media_public_key: Optional[str] = None,
    ) -> dict:
        msg = create_message(
            message_type=MSG_JOIN_ROOM,
            sender_id=self.user_id or "anonymous",
            room_id=room_id,
            payload={
                "room_id": room_id,
                "password": password,
                "username": self.username or "Guest",
                "audio_muted": audio_muted,
                "video_muted": video_muted,
                "media_public_key": media_public_key,
            },
        )
        resp = await self.client.send_and_wait(msg)
        if resp["payload"].get("status") == "OK":
            self.current_room_id = room_id
            participant = resp["payload"].get("participant", {})
            self.is_host = participant.get("is_host", False)
        return resp

    async def leave_room(self) -> None:
        if not self.current_room_id:
            return
        msg = create_message(
            message_type=MSG_LEAVE_ROOM,
            sender_id=self.user_id or "anonymous",
            room_id=self.current_room_id,
        )
        await self.client.send_message(msg)
        self.current_room_id = None
        self.is_host = False

    async def kick_participant(
        self, target_user_id: str, target_numeric_id: Optional[Any] = None
    ) -> None:
        payload: Dict[str, Any] = {"target_user_id": target_user_id}
        if target_numeric_id is not None:
            payload["target_numeric_id"] = target_numeric_id
        msg = create_message(
            message_type=MSG_HOST_KICK,
            sender_id=self.user_id,
            room_id=self.current_room_id,
            payload=payload,
        )
        await self.client.send_message(msg)

    async def end_room(self) -> None:
        msg = create_message(
            message_type=MSG_HOST_END_ROOM,
            sender_id=self.user_id,
            room_id=self.current_room_id,
        )
        await self.client.send_message(msg)

    async def approve_join(
        self, target_user_id: str, approved: bool, room_id: Optional[str] = None
    ) -> None:
        msg = create_message(
            message_type=MSG_HOST_APPROVE_JOIN,
            sender_id=self.user_id or "anonymous",
            room_id=room_id or self.current_room_id,
            payload={"target_user_id": target_user_id, "approved": bool(approved)},
        )
        await self.client.send_message(msg)

    async def cancel_join_request(self, room_id: str) -> None:
        msg = create_message(
            message_type=MSG_CANCEL_JOIN_REQUEST,
            sender_id=self.user_id or "anonymous",
            room_id=room_id,
            payload={"room_id": room_id},
        )
        await self.client.send_message(msg)

    async def update_mute_state(self, audio_muted: bool, video_muted: bool) -> None:
        msg = create_message(
            message_type=MSG_MUTE_STATE,
            sender_id=self.user_id,
            room_id=self.current_room_id,
            payload={"audio_muted": audio_muted, "video_muted": video_muted},
        )
        await self.client.send_message(msg)

    async def send_chat(self, text: str) -> None:
        if not self.current_room_id:
            return
        msg = create_message(
            message_type=MSG_CHAT,
            sender_id=self.user_id or "anonymous",
            room_id=self.current_room_id,
            payload={"text": text, "username": self.username or "User"},
        )
        await self.client.send_message(msg)
