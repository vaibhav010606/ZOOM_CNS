"""
X25519 Ephemeral Key Agreement & HKDF-SHA256 Key Derivation Engine
Enables secure end-to-end key distribution over the TLS control channel.
Uses Curve25519 elliptic curve Diffie-Hellman (RFC 7748) and HKDF (RFC 5869).
"""

import os
from typing import Tuple
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import x25519
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag


class KeyExchangeError(Exception):
    """Raised when key agreement, derivation, or unwrapping fails."""
    pass


class X25519KeyExchange:
    """
    Manages client-side X25519 keypair and pairwise key agreement.
    """

    def __init__(self):
        self._private_key = x25519.X25519PrivateKey.generate()
        self._public_key = self._private_key.public_key()

    @property
    def public_bytes(self) -> bytes:
        """Returns raw 32-byte public key."""
        from cryptography.hazmat.primitives import serialization
        return self._public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )

    def compute_shared_secret(self, peer_public_bytes: bytes) -> bytes:
        """Computes Diffie-Hellman shared secret with peer's raw 32-byte public key."""
        if len(peer_public_bytes) != 32:
            raise KeyExchangeError(f"Peer public key must be 32 bytes (got {len(peer_public_bytes)})")

        peer_pub = x25519.X25519PublicKey.from_public_bytes(peer_public_bytes)
        return self._private_key.exchange(peer_pub)

    @staticmethod
    def derive_key(
        shared_secret: bytes,
        salt: bytes = b"mini-conference-media-salt",
        info: bytes = b"room-media-key-distribution",
        key_length: int = 32,
    ) -> bytes:
        """Derives a 256-bit symmetric key from shared secret using HKDF-SHA256."""
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=key_length,
            salt=salt,
            info=info,
        )
        return hkdf.derive(shared_secret)

    def wrap_room_key(self, peer_public_bytes: bytes, room_key: bytes) -> bytes:
        """
        Encrypts the 32-byte room media key for a specific joining peer using AES-256-GCM
        keyed by the derived pairwise ECDH secret.
        Returns: [12-byte Nonce] + [Ciphertext + Tag]
        """
        shared_secret = self.compute_shared_secret(peer_public_bytes)
        pairwise_key = self.derive_key(shared_secret)
        aesgcm = AESGCM(pairwise_key)
        nonce = os.urandom(12)
        encrypted = aesgcm.encrypt(nonce, room_key, None)
        return nonce + encrypted

    def unwrap_room_key(self, sender_public_bytes: bytes, wrapped_data: bytes) -> bytes:
        """
        Decrypts the room media key delivered by the sender using pairwise ECDH.
        """
        if len(wrapped_data) < 28:  # 12-byte nonce + 16-byte tag minimum
            raise KeyExchangeError("Wrapped key data is truncated")

        nonce = wrapped_data[:12]
        ciphertext = wrapped_data[12:]

        shared_secret = self.compute_shared_secret(sender_public_bytes)
        pairwise_key = self.derive_key(shared_secret)
        aesgcm = AESGCM(pairwise_key)
        try:
            return aesgcm.decrypt(nonce, ciphertext, None)
        except InvalidTag:
            raise KeyExchangeError("Failed to unwrap room media key: Authentication tag mismatch")
