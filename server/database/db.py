"""
Database Connection & Repository
Provides thread-safe access to User and Meeting entities.
"""

import os
import logging
from typing import Optional, List
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import OperationalError
from server.database.models import Base, UserModel, MeetingModel

logger = logging.getLogger("database")


class Database:
    """Encapsulates SQLAlchemy engine and session factory with PostgreSQL/SQLite support."""

    def __init__(self, db_url: str = None):
        from server.config import DATABASE_URL
        primary_url = db_url or DATABASE_URL
        fallback_url = "sqlite:///./conferencing.db"

        try:
            connect_args = {"check_same_thread": False} if "sqlite" in primary_url else {}
            self.engine = create_engine(
                primary_url,
                connect_args=connect_args,
                pool_pre_ping=True,
                pool_recycle=300,
            )
            # Verify connectivity
            Base.metadata.create_all(bind=self.engine)
            self.active_url = primary_url
            logger.info(f"[+] Database connected using: {primary_url.split('@')[-1] if '@' in primary_url else primary_url}")
        except Exception as e:
            logger.warning(f"[!] Failed to connect to primary database ({e}). Falling back to local SQLite ({fallback_url}).")
            self.engine = create_engine(
                fallback_url,
                connect_args={"check_same_thread": False},
            )
            Base.metadata.create_all(bind=self.engine)
            self.active_url = fallback_url

        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    def get_session(self) -> Session:
        return self.SessionLocal()

    # User Operations
    def create_user(self, user_id: str, username: str, password_hash: str) -> Optional[UserModel]:
        with self.get_session() as session:
            existing = session.query(UserModel).filter(UserModel.username == username).first()
            if existing:
                return None
            user = UserModel(
                user_id=user_id,
                username=username,
                password_hash=password_hash,
            )
            session.add(user)
            session.commit()
            session.refresh(user)
            return user

    def get_user_by_username(self, username: str) -> Optional[UserModel]:
        with self.get_session() as session:
            return session.query(UserModel).filter(UserModel.username == username).first()

    def get_user_by_id(self, user_id: str) -> Optional[UserModel]:
        with self.get_session() as session:
            return session.query(UserModel).filter(UserModel.user_id == user_id).first()

    # Meeting Operations
    def create_meeting(
        self, room_id: str, title: str, host_id: str, password_hash: Optional[str] = None
    ) -> MeetingModel:
        with self.get_session() as session:
            existing = session.query(MeetingModel).filter(MeetingModel.room_id == room_id).first()
            if existing:
                existing.title = title
                existing.host_id = host_id
                existing.password_hash = password_hash
                existing.is_active = True
                session.commit()
                session.refresh(existing)
                return existing
            meeting = MeetingModel(
                room_id=room_id,
                title=title,
                host_id=host_id,
                password_hash=password_hash,
            )
            session.add(meeting)
            session.commit()
            session.refresh(meeting)
            return meeting

    def get_meeting(self, room_id: str) -> Optional[MeetingModel]:
        with self.get_session() as session:
            return session.query(MeetingModel).filter(MeetingModel.room_id == room_id).first()

    def set_meeting_active(self, room_id: str, is_active: bool) -> bool:
        with self.get_session() as session:
            meeting = session.query(MeetingModel).filter(MeetingModel.room_id == room_id).first()
            if meeting:
                meeting.is_active = is_active
                session.commit()
                return True
            return False
