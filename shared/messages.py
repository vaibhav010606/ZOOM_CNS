"""
Structured Control Message Definitions & Schemas
Every control message on the TCP/TLS channel follows a standardized JSON schema.
"""

import time
import uuid
from typing import Any, Dict, Optional
from shared.constants import PROTOCOL_VERSION


# Message Type Constants
MSG_REGISTER = "REGISTER"
MSG_REGISTER_RESP = "REGISTER_RESP"
MSG_LOGIN = "LOGIN"
MSG_LOGIN_RESP = "LOGIN_RESP"
MSG_CREATE_ROOM = "CREATE_ROOM"
MSG_CREATE_ROOM_RESP = "CREATE_ROOM_RESP"
MSG_JOIN_ROOM = "JOIN_ROOM"
MSG_JOIN_ROOM_RESP = "JOIN_ROOM_RESP"
MSG_LEAVE_ROOM = "LEAVE_ROOM"
MSG_PARTICIPANT_JOINED = "PARTICIPANT_JOINED"
MSG_PARTICIPANT_LEFT = "PARTICIPANT_LEFT"
MSG_ROOM_STATE = "ROOM_STATE"
MSG_MEDIA_ENDPOINT_REGISTER = "MEDIA_ENDPOINT_REGISTER"
MSG_KEY_EXCHANGE = "KEY_EXCHANGE"
MSG_CHAT = "CHAT"
MSG_MUTE_STATE = "MUTE_STATE"
MSG_HOST_KICK = "HOST_KICK"
MSG_HOST_END_ROOM = "HOST_END_ROOM"
MSG_JOIN_APPROVAL_REQUEST = "JOIN_APPROVAL_REQUEST"
MSG_HOST_APPROVE_JOIN = "HOST_APPROVE_JOIN"
MSG_CANCEL_JOIN_REQUEST = "CANCEL_JOIN_REQUEST"
MSG_PING = "PING"
MSG_PONG = "PONG"
MSG_ERROR = "ERROR"


def create_message(
    message_type: str,
    sender_id: str,
    room_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    message_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Constructs a valid, standardized control channel message.
    """
    return {
        "version": PROTOCOL_VERSION,
        "message_type": message_type,
        "message_id": message_id or str(uuid.uuid4()),
        "sender_id": sender_id,
        "room_id": room_id,
        "timestamp": time.time(),
        "payload": payload or {},
    }


def validate_message(msg: Dict[str, Any]) -> None:
    """
    Validates structural integrity of a received control message.
    Raises ValueError if required fields are missing or malformed.
    """
    if not isinstance(msg, dict):
        raise ValueError("Message must be a dictionary")

    required_fields = ["version", "message_type", "message_id", "sender_id", "timestamp", "payload"]
    for field in required_fields:
        if field not in msg:
            raise ValueError(f"Message missing mandatory field: '{field}'")

    if not isinstance(msg["message_type"], str):
        raise ValueError("message_type must be a string")

    if not isinstance(msg["payload"], dict):
        raise ValueError("payload must be a dictionary")

    if msg["version"] != PROTOCOL_VERSION:
        raise ValueError(f"Unsupported protocol version: {msg['version']}")
