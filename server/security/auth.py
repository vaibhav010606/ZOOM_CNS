"""
Argon2id Password Hashing Engine
Implements memory-hard, GPU-resistant password hashing using Argon2id.
Standard parameters:
- Type: Argon2id (hybrid data-dependent / data-independent)
- Memory cost: 64 MB (65536 KiB)
- Iterations: 2 passes
- Parallelism: 4 lanes
- Salt: 16 cryptographically random bytes
"""

import base64
import os
import hmac
from typing import Tuple
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id


def hash_password(
    password: str,
    salt: bytes = None,
    memory_cost: int = 65536,
    iterations: int = 2,
    lanes: int = 4,
    length: int = 32,
) -> str:
    """
    Hashes a plaintext password using Argon2id.
    Returns a self-contained string formatted as:
    $argon2id$v=19$m=<mem>,t=<iter>,p=<lanes>$<salt_b64>$<hash_b64>
    """
    if not isinstance(password, str):
        raise TypeError("Password must be a string")
    if len(password) == 0:
        raise ValueError("Password cannot be empty")

    salt_bytes = salt if salt is not None else os.urandom(16)
    kdf = Argon2id(
        salt=salt_bytes,
        length=length,
        iterations=iterations,
        lanes=lanes,
        memory_cost=memory_cost,
    )
    derived = kdf.derive(password.encode("utf-8"))

    salt_b64 = base64.b64encode(salt_bytes).decode("ascii")
    hash_b64 = base64.b64encode(derived).decode("ascii")
    return f"$argon2id$m={memory_cost},t={iterations},p={lanes}${salt_b64}${hash_b64}"


def verify_password(password: str, hashed: str) -> bool:
    """
    Verifies a plaintext password against a stored Argon2id hash string.
    Uses constant-time comparison to prevent timing attacks.
    """
    if not hashed.startswith("$argon2id$"):
        return False

    try:
        parts = hashed.split("$")
        # Format: ['', 'argon2id', 'm=65536,t=2,p=4', '<salt_b64>', '<hash_b64>']
        params = dict(item.split("=") for item in parts[2].split(","))
        memory_cost = int(params["m"])
        iterations = int(params["t"])
        lanes = int(params["p"])
        salt_bytes = base64.b64decode(parts[3])
        expected_hash = base64.b64decode(parts[4])

        kdf = Argon2id(
            salt=salt_bytes,
            length=len(expected_hash),
            iterations=iterations,
            lanes=lanes,
            memory_cost=memory_cost,
        )
        calculated = kdf.derive(password.encode("utf-8"))
        return hmac.compare_digest(calculated, expected_hash)
    except Exception:
        return False
