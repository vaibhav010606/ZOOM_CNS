"""
Server TLS Security Context Factory
Configures modern TLS 1.3 / 1.2 with secure cipher suites, forward secrecy, and strict options.
"""

import ssl
from pathlib import Path


def create_server_ssl_context(
    cert_path: str = "certificates/server.crt",
    key_path: str = "certificates/server.key",
    min_version: ssl.TLSVersion = ssl.TLSVersion.TLSv1_2,
) -> ssl.SSLContext:
    """
    Creates an SSLContext configured for the central control server.
    Enforces minimum TLS 1.2 (allowing TLS 1.3), loads the server keypair,
    and applies modern cryptographic security flags.
    """
    cert_file = Path(cert_path)
    key_file = Path(key_path)

    if not cert_file.exists():
        raise FileNotFoundError(f"Server certificate not found at: {cert_file.resolve()}")
    if not key_file.exists():
        raise FileNotFoundError(f"Server private key not found at: {key_file.resolve()}")

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = min_version

    # Minimum TLS version strictly disables TLS 1.0 and 1.1
    context.options |= ssl.OP_SINGLE_ECDH_USE
    context.options |= ssl.OP_CIPHER_SERVER_PREFERENCE

    # Modern forward-secret cipher suites for TLS 1.2 fallback
    context.set_ciphers(
        "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:"
        "ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305:"
        "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256"
    )

    context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    return context
