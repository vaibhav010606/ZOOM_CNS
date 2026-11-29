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

    async def create_room(self, title: str, password: Optional[str] = None) -> dict:
        msg = create_message(
            message_type=MSG_CREATE_ROOM,
            sender_id=self.user_id or "anonymous",
            payload={"title": title, "password": password},
        )
        resp = await self.client.send_and_wait(msg)
        if resp["payload"].get("status") == "OK":
            self.is_host = True
        return resp

    async def join_room(self, room_id: str, password: Optional[str] = None) -> dict:
        msg = create_message(
            message_type=MSG_JOIN_ROOM,
            sender_id=self.user_id or "anonymous",
            room_id=room_id,
            payload={
                "room_id": room_id,
                "password": password,
                "username": self.username or "Guest",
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

    async def kick_participant(self, target_user_id: str) -> None:
        msg = create_message(
            message_type=MSG_HOST_KICK,
            sender_id=self.user_id,
            room_id=self.current_room_id,
            payload={"target_user_id": target_user_id},
        )
        await self.client.send_message(msg)

    async def end_room(self) -> None:
        msg = create_message(
            message_type=MSG_HOST_END_ROOM,
            sender_id=self.user_id,
            room_id=self.current_room_id,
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
