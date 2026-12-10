"""
Central Control Message Dispatcher & Signaling Handler
Routes TCP JSON requests for Authentication, Room Lifecycle, Participant Notifications,
and Host Commands between database, room state, and client sessions.
"""

import base64
import logging
import secrets
import uuid
import zlib
from typing import Any, Optional
from server.control.tcp_server import AsyncTCPServer, ClientSession
from server.database.db import Database
from server.rooms.room_manager import (
    RoomManager,
    RoomError,
    RoomFullError,
    InvalidPasswordError,
    RoomNotFoundError,
    PermissionDeniedError,
)
from shared.constants import MAX_ROOM_PARTICIPANTS
from server.security.auth import hash_password, verify_password
from server.security.token_manager import TokenManager
from server.security import supabase_auth
from client_agent.security.key_exchange import KeyExchangeError, X25519KeyExchange
from shared.messages import (
    create_message,
    MSG_REGISTER,
    MSG_REGISTER_RESP,
    MSG_LOGIN,
    MSG_LOGIN_RESP,
    MSG_CREATE_ROOM,
    MSG_CREATE_ROOM_RESP,
    MSG_JOIN_ROOM,
    MSG_JOIN_ROOM_RESP,
    MSG_LEAVE_ROOM,
    MSG_PARTICIPANT_JOINED,
    MSG_PARTICIPANT_LEFT,
    MSG_ROOM_STATE,
    MSG_HOST_KICK,
    MSG_HOST_END_ROOM,
    MSG_JOIN_APPROVAL_REQUEST,
    MSG_HOST_APPROVE_JOIN,
    MSG_CANCEL_JOIN_REQUEST,
    MSG_MUTE_STATE,
    MSG_CHAT,
    MSG_ERROR,
)

logger = logging.getLogger("message_handler")


class ControlHandler:
    """Binds all control channel request handlers to the TCP Server."""

    def __init__(
        self,
        server: AsyncTCPServer,
        database: Optional[Database] = None,
        room_manager: Optional[RoomManager] = None,
        token_manager: Optional[TokenManager] = None,
        udp_relay_port: int = 9000,
        use_supabase_auth: Optional[bool] = None,
        udp_relay: Optional[Any] = None,
    ):
        self.server = server
        self.db = database or Database()
        self.room_manager = room_manager or RoomManager()
        self.token_manager = token_manager or TokenManager()
        self.udp_relay_port = udp_relay_port
        self.udp_relay = udp_relay
        if use_supabase_auth is not None:
            self.use_supabase_auth = use_supabase_auth
        else:
            self.use_supabase_auth = (database is None)
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.server.register_handler(MSG_REGISTER, self.handle_register)
        self.server.register_handler(MSG_LOGIN, self.handle_login)
        self.server.register_handler(MSG_CREATE_ROOM, self.handle_create_room)
        self.server.register_handler(MSG_JOIN_ROOM, self.handle_join_room)
        self.server.register_handler(MSG_LEAVE_ROOM, self.handle_leave_room)
        self.server.register_handler(MSG_HOST_KICK, self.handle_host_kick)
        self.server.register_handler(MSG_HOST_END_ROOM, self.handle_host_end_room)
        self.server.register_handler(MSG_HOST_APPROVE_JOIN, self.handle_host_approve_join)
        self.server.register_handler(MSG_CANCEL_JOIN_REQUEST, self.handle_cancel_join_request)
        self.server.register_handler(MSG_MUTE_STATE, self.handle_mute_state)
        self.server.register_handler(MSG_CHAT, self.handle_chat)
        self.server.set_disconnect_handler(self.handle_disconnect)

    def _get_host_session(self, room) -> Optional[ClientSession]:
        host_participant = room.participants.get(room.host_user_id)
        if not host_participant:
            return None
        return self.server.sessions.get(host_participant.session_id)

    def _evict_udp_member(self, room_id: str, participant) -> None:
        protocol = getattr(self.udp_relay, "protocol", None) if self.udp_relay else None
        numeric_id = getattr(participant, "numeric_id", None)
        if protocol is not None and room_id and numeric_id is not None:
            numeric_room_id = zlib.crc32(room_id.encode("utf-8")) & 0xFFFFFFFF
            protocol.remove_member(numeric_room_id, numeric_id)

    async def _notify_host_pending(self, room) -> None:
        host_session = self._get_host_session(room)
        if host_session and host_session.is_active:
            msg = create_message(
                MSG_ROOM_STATE,
                "server",
                room_id=room.room_id,
                payload={
                    "status": "PENDING_LIST_UPDATED",
                    "pending_requests": room.get_pending_list(),
                },
            )
            await host_session.send_message(msg)

    async def handle_disconnect(self, session: ClientSession) -> None:
        """Clean up pending requests, room membership, and host transfer on disconnect."""
        if session.pending_room_id:
            await self._remove_pending_for_session(session, session.pending_room_id)
        if session.room_id:
            await self.handle_leave_room(session, {"payload": {}})

    async def _remove_pending_for_session(self, session: ClientSession, room_id: Optional[str]) -> None:
        session.pending_room_id = None
        if not room_id:
            return
        room = self.room_manager.get_room(room_id)
        if not room:
            return
        removed = False
        for uid, req in list(room.pending_requests.items()):
            if req["session_id"] == session.session_id or uid == session.user_id:
                room.pending_requests.pop(uid, None)
                removed = True
        if removed:
            await self._notify_host_pending(room)

    async def handle_register(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        username = payload.get("username", "").strip()
        password = payload.get("password", "")

        if not username or not password:
            resp = create_message(
                MSG_REGISTER_RESP, "server", payload={"status": "ERROR", "reason": "Missing username or password"},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
            return

        if self.use_supabase_auth:
            # Register via Supabase Auth
            success, message, user_id = supabase_auth.register_user(username, password)
            if not success:
                resp = create_message(
                    MSG_REGISTER_RESP, "server", payload={"status": "ERROR", "reason": message},
                    message_id=msg["message_id"]
                )
            else:
                self.db.create_user(user_id, username, password_hash="supabase_managed")
                resp = create_message(
                    MSG_REGISTER_RESP, "server", payload={"status": "OK", "user_id": user_id, "username": username},
                    message_id=msg["message_id"]
                )
            await session.send_message(resp)
            return

        # Local registration
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        pw_hash = hash_password(password)
        created = self.db.create_user(user_id, username, pw_hash)
        if not created:
            resp = create_message(
                MSG_REGISTER_RESP, "server", payload={"status": "ERROR", "reason": "Username already exists"},
                message_id=msg["message_id"]
            )
        else:
            resp = create_message(
                MSG_REGISTER_RESP, "server", payload={"status": "OK", "user_id": user_id, "username": username},
                message_id=msg["message_id"]
            )
        await session.send_message(resp)

    async def handle_login(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        username = payload.get("username", "").strip()
        password = payload.get("password", "")

        if self.use_supabase_auth:
            # Authenticate via Supabase Auth
            success, message, session_data = supabase_auth.login_user(username, password)
            if not success or not session_data:
                resp = create_message(
                    MSG_LOGIN_RESP, "server", payload={"status": "ERROR", "reason": message or "Invalid credentials"},
                    message_id=msg["message_id"]
                )
                await session.send_message(resp)
                return

            user_id = session_data["user_id"]
            token = session_data["access_token"]
            actual_username = session_data["username"]

            if not self.db.get_user_by_id(user_id):
                self.db.create_user(user_id, actual_username, password_hash="supabase_managed")

            session.authenticated = True
            session.user_id = user_id

            resp = create_message(
                MSG_LOGIN_RESP, "server", payload={
                    "status": "OK",
                    "token": token,
                    "user_id": user_id,
                    "username": actual_username,
                },
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
            return

        # Local login
        user = self.db.get_user_by_username(username)
        if not user or not verify_password(password, user.password_hash):
            resp = create_message(
                MSG_LOGIN_RESP, "server", payload={"status": "ERROR", "reason": "Invalid credentials"},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
            return

        token = self.token_manager.issue_token(user.user_id, user.username)
        session.authenticated = True
        session.user_id = user.user_id

        resp = create_message(
            MSG_LOGIN_RESP, "server", payload={
                "status": "OK",
                "token": token,
                "user_id": user.user_id,
                "username": user.username,
            },
            message_id=msg["message_id"]
        )
        await session.send_message(resp)

    async def handle_create_room(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        title = str(payload.get("title") or "New meeting").strip() or "New meeting"
        password = payload.get("password") or None
        custom_room_id = payload.get("room_id") or payload.get("custom_room_id") or None
        require_approval = bool(payload.get("require_approval", False))
        allow_host_controls = bool(payload.get("allow_host_controls", True))
        raw_max = payload.get("max_participants")
        max_participants = MAX_ROOM_PARTICIPANTS if raw_max is None else raw_max

        if not session.user_id:
            resp = create_message(
                MSG_CREATE_ROOM_RESP, "server", payload={"status": "ERROR", "reason": "Authentication required"},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
            return

        try:
            room = self.room_manager.create_room(
                title=title,
                host_user_id=session.user_id,
                password=password,
                custom_room_id=custom_room_id,
                require_approval=require_approval,
                max_participants=max_participants,
                allow_host_controls=allow_host_controls,
            )
        except RoomError as err:
            resp = create_message(
                MSG_CREATE_ROOM_RESP, "server", payload={"status": "ERROR", "reason": str(err)},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
            return

        self.db.create_meeting(room.room_id, title, session.user_id, room.password_hash)

        resp = create_message(
            MSG_CREATE_ROOM_RESP, "server", payload={
                "status": "OK",
                "room_id": room.room_id,
                "title": room.title,
                "has_password": room.password_hash is not None,
                "require_approval": room.require_approval,
                "max_participants": room.max_participants,
                "allow_host_controls": room.allow_host_controls,
            },
            message_id=msg["message_id"]
        )
        await session.send_message(resp)

    async def handle_join_room(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        room_id = payload.get("room_id")
        password = payload.get("password")
        username = payload.get("username") or "Participant"

        if not session.user_id:
            # Generate ephemeral guest identity if not logged in
            session.user_id = msg.get("sender_id") or f"guest_{uuid.uuid4().hex[:8]}"

        try:
            exchange = X25519KeyExchange()
            public_key = None
            if payload.get("media_public_key") is not None:
                public_key = base64.b64decode(payload["media_public_key"], validate=True)
                exchange.compute_shared_secret(public_key)

            room = self.room_manager.validate_join(room_id=room_id, password=password)
            if room.require_approval and session.user_id != room.host_user_id:
                room.pending_requests[session.user_id] = {
                    "user_id": session.user_id,
                    "username": username,
                    "session_id": session.session_id,
                    "audio_muted": bool(payload.get("audio_muted", False)),
                    "video_muted": bool(payload.get("video_muted", False)),
                    "media_public_key": public_key,
                }
                session.pending_room_id = room_id
                await session.send_message(create_message(
                    MSG_JOIN_ROOM_RESP,
                    "server",
                    room_id=room_id,
                    payload={
                        "status": "WAITING_APPROVAL",
                        "room_id": room_id,
                        "title": room.title,
                    },
                    message_id=msg["message_id"],
                ))
                host_session = self._get_host_session(room)
                if host_session and host_session.is_active:
                    await host_session.send_message(create_message(
                        MSG_JOIN_APPROVAL_REQUEST,
                        "server",
                        room_id=room_id,
                        payload={
                            "room_id": room_id,
                            "user_id": session.user_id,
                            "username": username,
                            "pending_requests": room.get_pending_list(),
                        },
                    ))
                return

            room, participant = self.room_manager.join_room(
                room_id=room_id,
                user_id=session.user_id,
                username=username,
                session_id=session.session_id,
                password=password,
            )
            participant.audio_muted = bool(payload.get("audio_muted", False))
            participant.video_muted = bool(payload.get("video_muted", False))
            participant.media_public_key = public_key
            session.room_id = room_id
            session.pending_room_id = None

            # Respond with complete room state and media relay port
            resp = create_message(
                MSG_JOIN_ROOM_RESP, "server", room_id=room_id, payload={
                    "status": "OK",
                    "room": room.to_dict(),
                    "participant": participant.to_dict(),
                    "udp_relay_port": self.udp_relay_port,
                    "pending_requests": room.get_pending_list() if participant.is_host else [],
                    **(self._wrap_media_key(room, exchange, public_key) if public_key else {}),
                },
                message_id=msg["message_id"]
            )
            await session.send_message(resp)

            # Broadcast to other participants in this room that a new user joined
            joined_notify = create_message(
                MSG_PARTICIPANT_JOINED, "server", room_id=room_id, payload={
                    "participant": participant.to_dict(),
                    "participants": room.get_participants_list(),
                }
            )
            await self.server.broadcast_to_room(room_id, joined_notify, exclude_session_id=session.session_id)

        except (ValueError, TypeError, KeyExchangeError):
            await session.send_message(create_message(
                MSG_JOIN_ROOM_RESP, "server", room_id=room_id,
                payload={"status": "ERROR", "reason": "INVALID_MEDIA_KEY"},
                message_id=msg["message_id"],
            ))
        except RoomFullError as rfe:
            resp = create_message(
                MSG_JOIN_ROOM_RESP, "server", room_id=room_id, payload={"status": "ERROR", "reason": "ROOM_FULL", "details": str(rfe)},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
        except InvalidPasswordError:
            resp = create_message(
                MSG_JOIN_ROOM_RESP, "server", room_id=room_id, payload={"status": "ERROR", "reason": "INVALID_PASSWORD"},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)
        except RoomNotFoundError:
            resp = create_message(
                MSG_JOIN_ROOM_RESP, "server", room_id=room_id, payload={"status": "ERROR", "reason": "ROOM_NOT_FOUND"},
                message_id=msg["message_id"]
            )
            await session.send_message(resp)

    @staticmethod
    def _wrap_media_key(room, exchange, public_key):
        return {
            "media_epoch": room.media_epoch,
            "media_server_public_key": base64.b64encode(exchange.public_bytes).decode("ascii"),
            "wrapped_media_key": base64.b64encode(
                exchange.wrap_room_key(public_key, room.media_key)
            ).decode("ascii"),
        }

    async def _rotate_media_key(self, room):
        room.media_key = secrets.token_bytes(32)
        room.media_epoch += 1
        exchange = X25519KeyExchange()
        updates = [
            (session, create_message(
                MSG_ROOM_STATE, "server", room_id=room.room_id,
                payload={"status": "MEDIA_KEY_UPDATED",
                         **self._wrap_media_key(room, exchange, participant.media_public_key)},
            ))
            for participant in room.participants.values()
            if participant.media_public_key
            and (session := self.server.sessions.get(participant.session_id))
        ]
        for session, message in updates:
            try:
                await session.send_message(message)
            except (ConnectionError, OSError):
                logger.debug("Media key update could not reach a disconnected participant.")

    async def handle_leave_room(self, session: ClientSession, msg: dict) -> None:
        left_info = self.room_manager.leave_room(session.session_id)
        if left_info:
            room, participant = left_info
            room_id = room.room_id
            session.room_id = None
            self._evict_udp_member(room_id, participant)
            await self._rotate_media_key(room)

            # Host Migration if the host left and participants remain
            if participant.is_host and room.participant_count > 0:
                new_host = next(iter(room.participants.values()))
                new_host.is_host = True
                room.host_user_id = new_host.user_id
                logger.info(f"[*] Host transferred to {new_host.username} ({new_host.user_id}) in room {room_id}")

            # Broadcast to remaining participants
            leave_notify = create_message(
                MSG_PARTICIPANT_LEFT, "server", room_id=room_id, payload={
                    "user_id": participant.user_id,
                    "numeric_id": participant.numeric_id,
                    "username": participant.username,
                    "reason": "USER_LEFT",
                    "host_user_id": room.host_user_id if room.participant_count > 0 else None,
                    "remaining_participants": room.get_participants_list(),
                    **(
                        {"pending_requests": room.get_pending_list()}
                        if participant.is_host and room.participant_count > 0
                        else {}
                    ),
                }
            )
            await self.server.broadcast_to_room(room_id, leave_notify)

    async def handle_chat(self, session: ClientSession, msg: dict) -> None:
        room_id = msg.get("room_id") or session.room_id
        if not room_id:
            return
        payload = msg.get("payload", {})
        chat_broadcast = create_message(
            MSG_CHAT,
            sender_id=session.user_id or msg.get("sender_id", "anonymous"),
            room_id=room_id,
            payload={
                "user_id": session.user_id,
                "username": payload.get("username", "User"),
                "text": payload.get("text", ""),
                "timestamp": msg.get("timestamp"),
            },
        )
        await self.server.broadcast_to_room(room_id, chat_broadcast)

    async def handle_host_kick(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        room_id = msg.get("room_id") or session.room_id
        target_user_id = payload.get("target_user_id")
        target_numeric_id = payload.get("target_numeric_id")

        try:
            kicked = self.room_manager.kick_participant(
                room_id=room_id,
                requester_user_id=session.user_id,
                target_user_id=target_user_id,
                target_numeric_id=target_numeric_id,
            )
            # Find kicked participant's session and close or notify
            target_session = self.server.sessions.get(kicked.session_id)
            if target_session:
                kick_msg = create_message(
                    MSG_ERROR, "server", room_id=room_id, payload={"error": "KICKED_BY_HOST"}
                )
                await target_session.send_message(kick_msg)
                target_session.room_id = None

            # Broadcast departure to remaining room members
            self._evict_udp_member(room_id, kicked)
            room = self.room_manager.get_room(room_id)
            if room:
                await self._rotate_media_key(room)
            leave_notify = create_message(
                MSG_PARTICIPANT_LEFT, "server", room_id=room_id, payload={
                    "user_id": kicked.user_id,
                    "numeric_id": kicked.numeric_id,
                    "username": kicked.username,
                    "reason": "KICKED_BY_HOST",
                    "remaining_participants": room.get_participants_list() if room else [],
                }
            )
            await self.server.broadcast_to_room(room_id, leave_notify)

        except PermissionDeniedError as pde:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "PERMISSION_DENIED", "details": str(pde)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)
        except RoomNotFoundError as rnfe:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "ROOM_NOT_FOUND", "details": str(rnfe)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)
        except Exception as e:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "KICK_FAILED", "details": str(e)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)

    async def handle_host_end_room(self, session: ClientSession, msg: dict) -> None:
        room_id = msg.get("room_id") or session.room_id
        try:
            room = self.room_manager.end_room(room_id, requester_user_id=session.user_id)
            end_msg = create_message(
                MSG_ROOM_STATE, "server", room_id=room_id, payload={"status": "ROOM_ENDED"}
            )
            await self.server.broadcast_to_room(room_id, end_msg)
            for pending in list(room.pending_requests.values()):
                target_session = self.server.sessions.get(pending["session_id"])
                if target_session:
                    target_session.pending_room_id = None
                    if target_session.is_active:
                        await target_session.send_message(create_message(
                            MSG_ROOM_STATE,
                            "server",
                            room_id=room_id,
                            payload={
                                "status": "JOIN_DECLINED",
                                "reason": "ROOM_ENDED",
                                "message": "The host ended the meeting.",
                            },
                        ))
            room.pending_requests.clear()
            for s in self.server.sessions.values():
                if s.room_id == room_id:
                    s.room_id = None
            self.db.set_meeting_active(room_id, False)
        except PermissionDeniedError as pde:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "PERMISSION_DENIED", "details": str(pde)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)
        except RoomNotFoundError as rnfe:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "ROOM_NOT_FOUND", "details": str(rnfe)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)
        except Exception as e:
            err = create_message(
                MSG_ERROR, "server", room_id=room_id, payload={"error": "END_ROOM_FAILED", "details": str(e)},
                message_id=msg["message_id"]
            )
            await session.send_message(err)

    async def handle_cancel_join_request(self, session: ClientSession, msg: dict) -> None:
        room_id = msg.get("room_id") or msg.get("payload", {}).get("room_id") or session.pending_room_id
        await self._remove_pending_for_session(session, room_id)

    async def handle_host_approve_join(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        room_id = msg.get("room_id") or session.room_id
        target_user_id = payload.get("target_user_id")
        approved = bool(payload.get("approved", False))

        room = self.room_manager.get_room(room_id)
        if not room:
            await session.send_message(create_message(
                MSG_ERROR, "server", room_id=room_id,
                payload={"error": "ROOM_NOT_FOUND", "details": "Room not found"},
                message_id=msg.get("message_id"),
            ))
            return

        if session.user_id != room.host_user_id:
            await session.send_message(create_message(
                MSG_ERROR, "server", room_id=room_id,
                payload={"error": "PERMISSION_DENIED", "details": "Only the meeting host can admit or decline candidates"},
                message_id=msg.get("message_id"),
            ))
            return

        pending = room.pending_requests.pop(target_user_id, None)
        if not pending:
            await self._notify_host_pending(room)
            return

        target_session = self.server.sessions.get(pending["session_id"])
        if not target_session or not target_session.is_active:
            await self._notify_host_pending(room)
            return

        target_session.pending_room_id = None

        if not approved:
            await target_session.send_message(create_message(
                MSG_ROOM_STATE,
                "server",
                room_id=room_id,
                payload={
                    "status": "JOIN_DECLINED",
                    "reason": "HOST_DECLINED",
                    "message": "The host declined your request to join.",
                },
            ))
            await self._notify_host_pending(room)
            return

        try:
            participant = self.room_manager.admit_participant(
                room=room,
                user_id=pending["user_id"],
                username=pending["username"],
                session_id=target_session.session_id,
            )
        except RoomFullError as rfe:
            await target_session.send_message(create_message(
                MSG_ROOM_STATE,
                "server",
                room_id=room_id,
                payload={
                    "status": "JOIN_DECLINED",
                    "reason": "ROOM_FULL",
                    "message": str(rfe),
                },
            ))
            await session.send_message(create_message(
                MSG_ERROR,
                "server",
                room_id=room_id,
                payload={"error": "ROOM_FULL", "details": str(rfe)},
                message_id=msg.get("message_id"),
            ))
            await self._notify_host_pending(room)
            return

        participant.audio_muted = pending["audio_muted"]
        participant.video_muted = pending["video_muted"]
        public_key = pending["media_public_key"]
        participant.media_public_key = public_key
        target_session.room_id = room_id

        exchange = X25519KeyExchange()
        await target_session.send_message(create_message(
            MSG_ROOM_STATE,
            "server",
            room_id=room_id,
            payload={
                "status": "JOIN_APPROVED",
                "room": room.to_dict(),
                "participant": participant.to_dict(),
                "udp_relay_port": self.udp_relay_port,
                **(self._wrap_media_key(room, exchange, public_key) if public_key else {}),
            },
        ))

        joined_notify = create_message(
            MSG_PARTICIPANT_JOINED,
            "server",
            room_id=room_id,
            payload={
                "participant": participant.to_dict(),
                "participants": room.get_participants_list(),
            },
        )
        await self.server.broadcast_to_room(room_id, joined_notify, exclude_session_id=target_session.session_id)
        await self._notify_host_pending(room)

    async def handle_mute_state(self, session: ClientSession, msg: dict) -> None:
        payload = msg["payload"]
        room_id = msg.get("room_id") or session.room_id
        room = self.room_manager.get_room(room_id)
        if room:
            p = room.get_participant_by_session(session.session_id)
            if p:
                if "audio_muted" in payload:
                    p.audio_muted = bool(payload["audio_muted"])
                if "video_muted" in payload:
                    p.video_muted = bool(payload["video_muted"])

                # Broadcast state update to room
                state_msg = create_message(
                    MSG_MUTE_STATE, session.user_id, room_id=room_id, payload={
                        "user_id": p.user_id,
                        "numeric_id": p.numeric_id,
                        "audio_muted": p.audio_muted,
                        "video_muted": p.video_muted,
                    }
                )
                await self.server.broadcast_to_room(room_id, state_msg, exclude_session_id=session.session_id)
