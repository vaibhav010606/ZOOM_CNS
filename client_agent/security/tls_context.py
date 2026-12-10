"""
Client TLS Security Context Factory
Configures client-side TLS verification with CA certificate pinning for development/production.
"""

import ssl
from pathlib import Path


def create_client_ssl_context(
    ca_cert_path: str = "certificates/ca.crt",
    check_hostname: bool = True,
    min_version: ssl.TLSVersion = ssl.TLSVersion.TLSv1_2,
) -> ssl.SSLContext:
    """
    Creates an SSLContext for the client agent to connect to the control server.
    Pins the trusted CA certificate and enforces certificate validation.
    """
    ca_file = Path(ca_cert_path)
    if not ca_file.exists():
        raise FileNotFoundError(f"CA certificate not found at: {ca_file.resolve()}")

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = min_version
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = check_hostname
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        context.verify_flags |= ssl.VERIFY_X509_STRICT

    # Load the custom development Root CA
    context.load_verify_locations(cafile=str(ca_file))

    # Minimum TLS version strictly disables TLS 1.0 and 1.1

    return context
