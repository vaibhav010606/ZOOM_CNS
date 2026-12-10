"""
Development Certificate Generator
Creates a self-signed Root CA and Server TLS Certificate with Subject Alternative Names (SAN)
compatible with TLS 1.3 / 1.2 across Windows and macOS.
Zero external dependencies beyond the standard Python `cryptography` library.
"""

import os
import datetime
from pathlib import Path
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import ipaddress


def generate_dev_certs(cert_dir: str = "certificates"):
    out_path = Path(cert_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    ca_key_file = out_path / "ca.key"
    ca_crt_file = out_path / "ca.crt"
    server_key_file = out_path / "server.key"
    server_crt_file = out_path / "server.crt"

    print(f"[*] Generating self-signed TLS certificates in '{out_path.resolve()}'...")

    # 1. Generate Root CA Key
    ca_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=4096,
    )

    # 2. Generate Root CA Certificate
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "Mini-Conferencing Dev Root CA"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Computer Networks Lab"),
    ])
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None),
            critical=True,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(ca_ski, critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # 3. Generate Server Key
    server_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    # 4. Generate Server Certificate signed by CA
    server_subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Mini-Conferencing Server"),
    ])
    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_subject)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(
            x509.SubjectAlternativeName([
                x509.DNSName("localhost"),
                x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                x509.IPAddress(ipaddress.IPv6Address("::1")),
            ]),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None),
            critical=True,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(server_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ca_ski),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # 5. Write PEM files to disk
    with open(ca_key_file, "wb") as f:
        f.write(ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))

    with open(ca_crt_file, "wb") as f:
        f.write(ca_cert.public_bytes(serialization.Encoding.PEM))

    with open(server_key_file, "wb") as f:
        f.write(server_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        ))

    with open(server_crt_file, "wb") as f:
        f.write(server_cert.public_bytes(serialization.Encoding.PEM))

    print(f"[+] Successfully generated:")
    print(f"    - Root CA:     {ca_crt_file}")
    print(f"    - CA Key:      {ca_key_file}")
    print(f"    - Server Cert: {server_crt_file}")
    print(f"    - Server Key:  {server_key_file}")


if __name__ == "__main__":
    generate_dev_certs()
