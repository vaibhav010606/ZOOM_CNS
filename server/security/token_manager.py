"""
Supabase JWT Token Validator
Validates Supabase access_tokens using the project's JWKS endpoint.
Supports ES256 and RS256 algorithms.
Includes local revocation cache for instant logout.
"""

import logging
import time
from typing import Optional, Dict
import jwt
from jwt import PyJWKClient, PyJWKClientError

from server.config import SUPABASE_JWKS_URL

logger = logging.getLogger("token_manager")

_jwks_client: Optional[PyJWKClient] = None


def _get_jwks_client() -> PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = PyJWKClient(SUPABASE_JWKS_URL, cache_jwk_set=True, lifespan=600)
    return _jwks_client


class TokenManager:
    """
    Supabase JWT-backed token validator.
    Accepts Supabase access_tokens (ES256/RS256 JWTs).
    Maintains a local revocation set for instant invalidation.
    """

    def __init__(self, default_ttl_seconds: int = 86400):
        self._revoked: Dict[str, float] = {}   # token -> revoked_at timestamp
        self._mock_tokens: Dict[str, dict] = {} # For unit test compatibility
        self.default_ttl = default_ttl_seconds

    def validate_token(self, token: str) -> Optional[dict]:
        """
        Validates a Supabase JWT access_token.
        Returns session dict { user_id, username, issued_at, expires_at } or None.
        """
        if not token:
            return None

        # Check revocation list first
        if token in self._revoked:
            return None

        # Check mock tokens (for unit tests without network)
        if token in self._mock_tokens:
            entry = self._mock_tokens[token]
            if time.time() > entry["expires_at"]:
                self.revoke_token(token)
                return None
            return entry

        try:
            jwks_client = _get_jwks_client()
            signing_key = jwks_client.get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=["ES256", "RS256"],
                options={"verify_exp": True},
                audience="authenticated",
            )

            user_id = payload.get("sub")
            user_meta = payload.get("user_metadata") or {}
            username = user_meta.get("username") or payload.get("email", "").split("@")[0]

            return {
                "user_id": user_id,
                "username": username,
                "issued_at": payload.get("iat", time.time()),
                "expires_at": payload.get("exp", time.time() + self.default_ttl),
            }

        except PyJWKClientError as e:
            logger.warning(f"[!] JWKS fetch error: {e}")
            return None
        except jwt.ExpiredSignatureError:
            logger.debug("[!] Token expired")
            return None
        except jwt.InvalidTokenError as e:
            logger.debug(f"[!] Invalid token: {e}")
            return None
        except Exception as e:
            logger.warning(f"[!] Token verification exception: {e}")
            return None

    def issue_token(self, user_id: str, username: str, ttl_seconds: Optional[int] = None) -> str:
        """
        Issues an ephemeral token (for internal unit tests).
        In production, tokens are issued by Supabase Auth upon login.
        """
        import secrets
        token = f"mock_{secrets.token_urlsafe(32)}"
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        now = time.time()
        self._mock_tokens[token] = {
            "user_id": user_id,
            "username": username,
            "issued_at": now,
            "expires_at": now + ttl,
        }
        return token

    def revoke_token(self, token: str) -> None:
        """Adds token to revocation set."""
        self._revoked[token] = time.time()
        self._mock_tokens.pop(token, None)
        # Prune old revocations (> 24 h)
        cutoff = time.time() - 86400
        self._revoked = {t: ts for t, ts in self._revoked.items() if ts > cutoff}

    def prune_expired(self) -> int:
        """Prunes expired mock tokens and old revocations."""
        now = time.time()
        expired_mock = [t for t, entry in self._mock_tokens.items() if now > entry["expires_at"]]
        for t in expired_mock:
            del self._mock_tokens[t]

        cutoff = time.time() - 86400
        before = len(self._revoked)
        self._revoked = {t: ts for t, ts in self._revoked.items() if ts > cutoff}
        return len(expired_mock) + (before - len(self._revoked))
