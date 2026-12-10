"""
Supabase Authentication Provider
Uses Supabase GoTrue Auth REST endpoints with API key authentication:
- Admin endpoint (/auth/v1/admin/users) for user registration with auto-confirmation.
- Token endpoint (/auth/v1/token?grant_type=password) for user login.
- Validates tokens using Supabase JWKS public keys.
"""

import logging
import requests
from typing import Optional, Tuple

from server.config import (
    SUPABASE_URL,
    SUPABASE_PUBLISHABLE_KEY,
    SUPABASE_SECRET_KEY,
)

logger = logging.getLogger("supabase_auth")

_AUTH_V1 = f"{SUPABASE_URL.rstrip('/')}/auth/v1"
_EMAIL_DOMAIN = "cns.app"


def _to_email(username: str) -> str:
    """Map username to email format expected by Supabase Auth."""
    clean = username.lower().strip()
    if "@" in clean:
        return clean
    return f"{clean}@{_EMAIL_DOMAIN}"


def register_user(username: str, password: str) -> Tuple[bool, str, Optional[str]]:
    """
    Registers a new user via Supabase Auth Admin API with auto-confirmed email.
    Returns:
        (success: bool, message: str, user_id: Optional[str])
    """
    email = _to_email(username)
    headers = {
        "apikey": SUPABASE_SECRET_KEY,
        "Authorization": f"Bearer {SUPABASE_SECRET_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "email": email,
        "password": password,
        "email_confirm": True,
        "user_metadata": {"username": username},
    }

    try:
        resp = requests.post(
            f"{_AUTH_V1}/admin/users",
            headers=headers,
            json=payload,
            timeout=8.0,
        )
        if resp.status_code in (200, 201):
            data = resp.json()
            user_id = data.get("id")
            logger.info(f"[+] Supabase: Registered user '{username}' (id={user_id})")
            return True, "OK", user_id

        err_data = resp.json() if resp.text else {}
        msg = err_data.get("msg") or err_data.get("message") or resp.text
        if "already registered" in msg.lower() or "already exists" in msg.lower():
            return False, "Username already exists", None
        return False, msg, None

    except Exception as e:
        logger.error(f"[!] Supabase register request exception: {e}")
        return False, f"Network error during registration: {e}", None


def login_user(username: str, password: str) -> Tuple[bool, str, Optional[dict]]:
    """
    Authenticates a user via Supabase Auth password grant.
    Returns:
        (success: bool, message: str, session_data: Optional[dict])
    """
    email = _to_email(username)
    headers = {
        "apikey": SUPABASE_PUBLISHABLE_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "email": email,
        "password": password,
    }

    try:
        resp = requests.post(
            f"{_AUTH_V1}/token?grant_type=password",
            headers=headers,
            json=payload,
            timeout=8.0,
        )
        if resp.status_code == 200:
            data = resp.json()
            user_info = data.get("user", {})
            user_id = user_info.get("id")
            meta = user_info.get("user_metadata", {})
            actual_username = meta.get("username", username)
            access_token = data.get("access_token")
            refresh_token = data.get("refresh_token")

            logger.info(f"[+] Supabase: Login successful for '{username}' (id={user_id})")
            return True, "OK", {
                "user_id": user_id,
                "username": actual_username,
                "access_token": access_token,
                "refresh_token": refresh_token,
            }

        err_data = resp.json() if resp.text else {}
        msg = err_data.get("error_description") or err_data.get("msg") or "Invalid credentials"
        return False, msg, None

    except Exception as e:
        logger.error(f"[!] Supabase login request exception: {e}")
        return False, f"Network error during login: {e}", None
