"""
Central Server Configuration
Supabase PostgreSQL and Supabase Auth credentials loaded from environment / .env
"""
import os
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Supabase PostgreSQL Connection
# ---------------------------------------------------------------------------
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./conferencing.db")

# ---------------------------------------------------------------------------
# Supabase Project Credentials
# ---------------------------------------------------------------------------
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY", "")
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "")
SUPABASE_JWKS_URL = os.getenv("SUPABASE_JWKS_URL") or (
    f"{SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json" if SUPABASE_URL else ""
)

# ---------------------------------------------------------------------------
# JWT Verification
# ---------------------------------------------------------------------------
# Supabase JWT secret — also available via JWKS endpoint above
# Fallback to simple secret if JWKS not available
SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "")
