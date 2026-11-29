"""
AES-256-GCM Authenticated Media Encryption Engine
Performs Authenticated Encryption with Associated Data (AEAD) for real-time UDP datagrams.
Guarantees:
1. Confidentiality: 256-bit symmetric key encryption.
2. Integrity & Authenticity: 128-bit authentication tag with the 40-byte binary header as Associated Data (AAD).
3. Nonce Safety: Deterministic 96-bit nonce (4-byte sender ID + 8-byte monotonic counter).
4. Key Rotation: Epoch-indexed key rotation with grace period for in-flight datagrams.
"""

import struct
import time
from typing import Dict, Optional, Tuple
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from shared.constants import AES_KEY_SIZE, AES_GCM_NONCE_SIZE, AES_GCM_TAG_SIZE


class CryptoSecurityError(Exception):
    """Raised when authentication tag verification fails or cryptographic parameters are invalid."""
    pass


class MediaCryptoEngine:
    """
    Encrypts outgoing and decrypts incoming UDP media payloads.
    """

    def __init__(self, sender_id: int, room_key: Optional[bytes] = None, epoch: int = 1):
        self.sender_id = sender_id & 0xFFFFFFFF
        self.epoch = epoch
        self.room_key: Optional[bytes] = None
        self._aesgcm: Optional[AESGCM] = None
        self._previous_keys: Dict[int, Tuple[AESGCM, float]] = {}  # epoch -> (AESGCM, expiry_time)

        # Monotonic 64-bit Nonce Counter (starts at 1)
        self._nonce_counter: int = 1

        if room_key:
            self.set_room_key(room_key, epoch)

    def set_room_key(self, new_key: bytes, epoch: int, grace_period_seconds: float = 5.0) -> None:
        """
        Updates the active room encryption key and archives the old key for a grace period
        to decrypt any in-flight datagrams.
        """
        if len(new_key) != AES_KEY_SIZE:
            raise ValueError(f"Room media key must be {AES_KEY_SIZE} bytes (got {len(new_key)})")

        if self._aesgcm:
            # Archive previous key with an expiration timestamp
            self._previous_keys[self.epoch] = (self._aesgcm, time.time() + grace_period_seconds)

        self.room_key = new_key
        self.epoch = epoch
        self._aesgcm = AESGCM(new_key)
        # Reset counter on new key establishment
        self._nonce_counter = 1

    def _generate_nonce(self) -> bytes:
        """
        Constructs a guaranteed unique 12-byte (96-bit) nonce:
        [4 Bytes: Sender ID (uint32)] + [8 Bytes: Monotonic Counter (uint64)]
        """
        counter = self._nonce_counter
        self._nonce_counter = (self._nonce_counter + 1) & 0xFFFFFFFFFFFFFFFF

        if self._nonce_counter == 0:
            raise CryptoSecurityError("Nonce counter wrapped! Key rotation required immediately.")

        return struct.pack("!IQ", self.sender_id, counter)

    def encrypt_payload(self, plaintext: bytes, header_aad: bytes) -> Tuple[bytes, bytes]:
        """
        Encrypts plaintext payload under AES-256-GCM.
        Binds the 40-byte unencrypted UDP header as Associated Data (AAD).
        Returns:
            nonce: 12-byte unique IV
            ciphertext_with_tag: encrypted ciphertext ending with 16-byte GCM authentication tag
        """
        if not self._aesgcm:
            raise CryptoSecurityError("No active room key configured for encryption")

        nonce = self._generate_nonce()
        ciphertext_with_tag = self._aesgcm.encrypt(nonce, plaintext, header_aad)
        return nonce, ciphertext_with_tag

    def decrypt_payload(
        self, nonce: bytes, ciphertext_with_tag: bytes, header_aad: bytes
    ) -> bytes:
        """
        Verifies 16-byte authentication tag and decrypts ciphertext.
        Checks active key, falling back to recent grace-period keys if necessary.
        Raises CryptoSecurityError if the tag does not match (tampering / corruption).
        """
        if len(nonce) != AES_GCM_NONCE_SIZE:
            raise CryptoSecurityError(f"Nonce must be {AES_GCM_NONCE_SIZE} bytes (got {len(nonce)})")

        if len(ciphertext_with_tag) < AES_GCM_TAG_SIZE:
            raise CryptoSecurityError("Ciphertext is shorter than 16-byte authentication tag")

        now = time.time()

        # 1. Try active current key
        if self._aesgcm:
            try:
                return self._aesgcm.decrypt(nonce, ciphertext_with_tag, header_aad)
            except InvalidTag:
                pass  # May have been encrypted with previous epoch key

        # 2. Try previous unexpired epoch keys
        expired_epochs = []
        for epoch, (old_cipher, expiry) in self._previous_keys.items():
            if now > expiry:
                expired_epochs.append(epoch)
                continue
            try:
                return old_cipher.decrypt(nonce, ciphertext_with_tag, header_aad)
            except InvalidTag:
                continue

        # Clean up expired keys
        for ep in expired_epochs:
            del self._previous_keys[ep]

        raise CryptoSecurityError(
            "Decryption failed: Authentication tag verification rejected (tampered or corrupt packet)"
        )
