"""Tests for automatic self-signed TLS certificate generation."""

from __future__ import annotations

from pathlib import Path

from cryptography import x509

from webcam_aing.certs import create_ssl_context, ensure_self_signed_cert


def test_cert_generation_and_san_ips(tmp_path: Path) -> None:
    cert_path, key_path = ensure_self_signed_cert(tmp_path, ["192.168.1.42", "10.0.0.5"])

    assert cert_path.is_file()
    assert key_path.is_file()

    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    san_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    san_dns = set(san.get_values_for_type(x509.DNSName))

    assert "192.168.1.42" in san_ips
    assert "10.0.0.5" in san_ips
    assert "127.0.0.1" in san_ips
    assert "localhost" in san_dns

    # Should build a valid server SSLContext
    ctx = create_ssl_context(cert_path, key_path)
    assert ctx is not None


def test_cert_reused_when_ips_match_and_regenerated_on_new_ip(tmp_path: Path) -> None:
    cert_path, _ = ensure_self_signed_cert(tmp_path, ["192.168.1.10"])
    first_bytes = cert_path.read_bytes()

    # Same IP set -> reused without regenerating
    cert_path_2, _ = ensure_self_signed_cert(tmp_path, ["192.168.1.10"])
    assert cert_path_2.read_bytes() == first_bytes

    # New IP -> automatically regenerated to cover new SAN
    cert_path_3, _ = ensure_self_signed_cert(tmp_path, ["192.168.1.10", "192.168.137.1"])
    new_bytes = cert_path_3.read_bytes()
    assert new_bytes != first_bytes

    cert = x509.load_pem_x509_certificate(new_bytes)
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    san_ips = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    assert "192.168.137.1" in san_ips
