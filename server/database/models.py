"""
Database Models for Persistence
Defines schema for Users and Meetings with Argon2id password hash storage.
"""

import time
import uuid
from sqlalchemy import Column, String, Float, Boolean, Integer
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class UserModel(Base):
    """User account record."""
    __tablename__ = "users"

    user_id = Column(String(64), primary_key=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    password_hash = Column(String(256), nullable=False)
    created_at = Column(Float, default=time.time)

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "created_at": self.created_at,
        }


class MeetingModel(Base):
    """Persistent meeting room record."""
    __tablename__ = "meetings"

    room_id = Column(String(64), primary_key=True)
    title = Column(String(128), nullable=False)
    host_id = Column(String(64), nullable=False, index=True)
    password_hash = Column(String(256), nullable=True)  # Null if open room
    created_at = Column(Float, default=time.time)
    is_active = Column(Boolean, default=True)

    def to_dict(self) -> dict:
        return {
            "room_id": self.room_id,
            "title": self.title,
            "host_id": self.host_id,
            "has_password": self.password_hash is not None,
            "created_at": self.created_at,
            "is_active": self.is_active,
        }
