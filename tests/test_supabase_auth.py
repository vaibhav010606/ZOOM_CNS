"""
Integration & Unit Tests for Supabase Auth and JWT Verification
Verifies:
1. User registration via Supabase Auth Admin API (auto-confirmed).
2. User login via Supabase password grant (returns ES256 JWT access_token).
3. JWT validation via Supabase JWKS public keys.
4. Session revocation and token manager lifecycle.
"""

import time
import uuid
import pytest
from server import config
from server.security import supabase_auth
from server.security.token_manager import TokenManager


def test_supabase_auth_end_to_end():
    """Verify live registration, login, and JWT validation against Supabase."""
    required = ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_PUBLISHABLE_KEY")
    missing = [name for name in required if not getattr(config, name)]
    if len(missing) == len(required):
        pytest.skip("Live Supabase Auth requires " + ", ".join(required))
    assert not missing, "Incomplete Supabase configuration. Missing " + ", ".join(missing)
    unique_user = f"user_{uuid.uuid4().hex[:8]}"
    unique_pass = f"Test-{uuid.uuid4().hex}!1aA"

    # 1. Register user
    reg_ok, reg_msg, user_id = supabase_auth.register_user(unique_user, unique_pass)
    assert reg_ok is True, f"Registration failed: {reg_msg}"
    assert user_id is not None
    assert len(user_id) > 10

    # 2. Login user
    login_ok, login_msg, session_data = supabase_auth.login_user(unique_user, unique_pass)
    assert login_ok is True, f"Login failed: {login_msg}"
    assert session_data is not None
    assert session_data["user_id"] == user_id
    assert session_data["username"] == unique_user
    assert "access_token" in session_data

    # 3. Validate JWT token using JWKS public keys
    token = session_data["access_token"]
    tm = TokenManager()
    validated = tm.validate_token(token)
    assert validated is not None, "Failed to validate Supabase JWT via JWKS"
    assert validated["user_id"] == user_id
    assert validated["username"] == unique_user

    # 4. Test token revocation
    tm.revoke_token(token)
    revoked_check = tm.validate_token(token)
    assert revoked_check is None, "Revoked token was still accepted"


def test_mock_token_manager_lifecycle():
    """Verify mock token issuance and expiration for offline/unit test isolation."""
    tm = TokenManager(default_ttl_seconds=1)
    tok = tm.issue_token(user_id="usr_test123", username="testuser", ttl_seconds=0.2)
    assert tok.startswith("mock_")

    # Immediate validation succeeds
    val = tm.validate_token(tok)
    assert val is not None
    assert val["user_id"] == "usr_test123"

    # Wait for expiration
    time.sleep(0.3)
    exp = tm.validate_token(tok)
    assert exp is None


def test_to_email_accepts_username_and_email():
    """Verify _to_email maps plain usernames to @cns.app and preserves full email addresses."""
    assert supabase_auth._to_email("vaibhav") == "vaibhav@cns.app"
    assert supabase_auth._to_email("  Vaibhav@Example.com ") == "vaibhav@example.com"
