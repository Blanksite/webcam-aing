"""Automatic self-signed TLS certificate generation with LAN IP SANs."""

from __future__ import annotations

import datetime as dt
import ipaddress
import ssl
from pathlib import Path
from typing import Iterable

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _normalize_ips(ips: Iterable[str]) -> list[str]:
    unique: set[str] = {"127.0.0.1"}
    for raw in ips:
        try:
            addr = ipaddress.ip_address(raw)
            if addr.version == 4:
                unique.add(str(addr))
        except ValueError:
            continue
    return sorted(unique)


def _cert_matches_ips(cert_path: Path, expected_ips: list[str]) -> bool:
    if not cert_path.is_file():
        return False
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    except Exception:
        return False

    now = dt.datetime.now(dt.timezone.utc)
    # Regenerate if expired or expiring within 7 days
    if cert.not_valid_after_utc <= now + dt.timedelta(days=7):
        return False

    try:
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        cert_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    except x509.ExtensionNotFound:
        return False

    return set(expected_ips).issubset(cert_ips)


def ensure_self_signed_cert(
    cert_dir: Path,
    lan_ips: Iterable[str],
    common_name: str = "Webcam Aing Local",
) -> tuple[Path, Path]:
    """Ensure a valid self-signed cert/key pair exists covering all current LAN IPs."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "webcam-aing.crt"
    key_path = cert_dir / "webcam-aing.key"

    normalized_ips = _normalize_ips(lan_ips)
    if key_path.is_file() and _cert_matches_ips(cert_path, normalized_ips):
        return cert_path, key_path

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Webcam Aing"),
        ]
    )

    san_entries: list[x509.GeneralName] = [x509.DNSName("localhost")]
    for ip_str in normalized_ips:
        san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))

    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        # Stay well under Apple's 825-day maximum certificate lifetime for iOS Safari
        .not_valid_after(now + dt.timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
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
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(
            x509.SubjectAlternativeName(san_entries),
            critical=False,
        )
        .sign(private_key=private_key, algorithm=hashes.SHA256())
    )

    key_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    cert_bytes = cert.public_bytes(serialization.Encoding.PEM)

    key_path.write_bytes(key_bytes)
    cert_path.write_bytes(cert_bytes)
    return cert_path, key_path


def create_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
    """Create an aiohttp-ready TLS server context."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx
