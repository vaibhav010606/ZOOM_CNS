"""
Unit Tests for Authentication Engine, Argon2id, and Session Token Manager
"""

import time
import pytest
from server.security.auth import hash_password, verify_password
from server.security.token_manager import TokenManager
from server.database.db import Database


def test_argon2id_hash_and_verify():
    """Verify password hashing with Argon2id and constant-time verification."""
    password = "CorrectHorseBatteryStaple2026!"
    hashed = hash_password(password)

    # Verify formatting
    assert hashed.startswith("$argon2id$")
    assert "m=65536" in hashed
    assert "t=2" in hashed
    assert "p=4" in hashed

    # Verify correct password succeeds
    assert verify_password(password, hashed) is True

    # Verify incorrect passwords fail
    assert verify_password("WrongPassword!", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password("correcthorsebatterystaple2026!", hashed) is False


def test_token_manager_lifecycle():
    """Verify session token issuance, validation, expiration, and revocation."""
    tm = TokenManager(default_ttl_seconds=1)  # 1 second TTL for test
    token = tm.issue_token(user_id="usr_123", username="alice")
    assert isinstance(token, str)
    assert len(token) > 20

    # Immediate validation succeeds
    session = tm.validate_token(token)
    assert session is not None
    assert session["user_id"] == "usr_123"
    assert session["username"] == "alice"

    # Revocation works
    tm.revoke_token(token)
    assert tm.validate_token(token) is None

    # Expiration works
    token_exp = tm.issue_token(user_id="usr_456", username="bob", ttl_seconds=0.1)
    time.sleep(0.15)
    assert tm.validate_token(token_exp) is None


def test_database_user_uniqueness(tmp_path):
    """Verify database user creation and uniqueness constraints."""
    db_file = tmp_path / "test.db"
    db = Database(f"sqlite:///{db_file}")

    pw_hash = hash_password("pass123")
    user1 = db.create_user("u1", "charlie", pw_hash)
    assert user1 is not None
    assert user1.username == "charlie"

    # Duplicate username attempt returns None
    user_dup = db.create_user("u2", "charlie", pw_hash)
    assert user_dup is None
