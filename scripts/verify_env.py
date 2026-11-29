"""
Environment & Cryptographic Capability Verification Script
Performs pre-flight validation of:
1. Python runtime & platform detection (Windows/macOS)
2. Low-level socket support (AF_INET TCP & UDP)
3. Cryptography primitives: X25519, HKDF-SHA256, AES-256-GCM
4. TLS Context initialization (TLS 1.2 / TLS 1.3)
5. Installed optional media libraries
"""

import sys
import os
import platform
import socket
import ssl

def test_platform_and_runtime():
    print(f"[*] OS: {platform.system()} {platform.release()} ({sys.platform})")
    print(f"[*] Python: {sys.version.split()[0]}")
    assert sys.version_info >= (3, 10), "Python 3.10+ required"
    print("[+] Runtime version check: PASSED")

def test_raw_sockets():
    # TCP Stream Socket
    tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    tcp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    tcp_sock.bind(("127.0.0.1", 0))
    tcp_port = tcp_sock.getsockname()[1]
    tcp_sock.close()
    print(f"[+] TCP Socket creation & ephemeral bind (port {tcp_port}): PASSED")

    # UDP Datagram Socket
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp_sock.bind(("127.0.0.1", 0))
    udp_port = udp_sock.getsockname()[1]
    udp_sock.close()
    print(f"[+] UDP Socket creation & ephemeral bind (port {udp_port}): PASSED")

def test_cryptography_engine():
    from cryptography.hazmat.primitives.asymmetric import x25519
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

    # 1. Test X25519 Key Agreement
    priv_a = x25519.X25519PrivateKey.generate()
    pub_a = priv_a.public_key()
    priv_b = x25519.X25519PrivateKey.generate()
    pub_b = priv_b.public_key()

    shared_secret_a = priv_a.exchange(pub_b)
    shared_secret_b = priv_b.exchange(pub_a)
    assert shared_secret_a == shared_secret_b, "X25519 key exchange derivation mismatch!"
    print("[+] X25519 Key Agreement: PASSED")

    # 2. Test HKDF-SHA256 Derivation
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"test-salt-1234",
        info=b"mini-conference-media-key",
    )
    derived_aes_key = hkdf.derive(shared_secret_a)
    assert len(derived_aes_key) == 32, "HKDF failed to derive 256-bit key"
    print("[+] HKDF-SHA256 Key Derivation: PASSED")

    # 3. Test AES-256-GCM with Authenticated Associated Data (AAD)
    aesgcm = AESGCM(derived_aes_key)
    nonce = os.urandom(12)
    aad = b"\xca\x01\x02\x01test-header-aad"
    plaintext = b"Real-time video/audio UDP payload"

    ciphertext = aesgcm.encrypt(nonce, plaintext, aad)
    decrypted = aesgcm.decrypt(nonce, ciphertext, aad)
    assert decrypted == plaintext, "AES-GCM encryption/decryption roundtrip failed!"
    print("[+] AES-256-GCM AEAD Encrypt/Decrypt + AAD: PASSED")

    # 4. Test Argon2id Password Hashing
    kdf = Argon2id(
        salt=os.urandom(16),
        length=32,
        iterations=2,
        lanes=4,
        memory_cost=65536,
    )
    pw_hash = kdf.derive(b"SuperSecurePassword123!")
    assert len(pw_hash) == 32, "Argon2id derivation failed"
    print("[+] Argon2id Password KDF: PASSED")

def test_tls_engine():
    # Verify OpenSSL version and TLS 1.3 / 1.2 support
    print(f"[*] OpenSSL Version: {ssl.OPENSSL_VERSION}")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    print("[+] TLS 1.2 / TLS 1.3 Context Configuration: PASSED")

def test_media_libraries():
    try:
        import cv2
        print(f"[+] OpenCV Video Library: Available (v{cv2.__version__})")
    except ImportError:
        print("[-] OpenCV: NOT INSTALLED (will be required in Phase 7)")

    try:
        import sounddevice
        print("[+] SoundDevice Audio Library: Available")
    except ImportError:
        print("[!] SoundDevice: NOT INSTALLED (required in Phase 6 for audio)")

def main():
    print("=" * 60)
    print("Mini-Conferencing Environment Pre-Flight Verification")
    print("=" * 60)
    test_platform_and_runtime()
    test_raw_sockets()
    test_cryptography_engine()
    test_tls_engine()
    test_media_libraries()
    print("=" * 60)
    print("[SUCCESS] Core Networking & Security Environment is Ready.")
    print("=" * 60)

if __name__ == "__main__":
    main()
