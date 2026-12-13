"""Self-signed TLS certificate for local HTTPS, needed for phone camera/microphone access."""
from __future__ import annotations

import datetime as dt
import ipaddress
from pathlib import Path

from .pairing import local_ip


def ensure_cert(certs_dir: str | Path, ip: str | None = None) -> tuple[Path, Path]:
    """Create certs/server.crt and server.key covering the LAN IP if they do not exist."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    certs = Path(certs_dir)
    certs.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = certs / "server.crt", certs / "server.key"
    lan = ip or local_ip()
    if cert_path.exists() and key_path.exists():
        # Regenerate when the LAN address changed (phones would otherwise see a name mismatch).
        try:
            existing = x509.load_pem_x509_certificate(cert_path.read_bytes())
            san = existing.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            if ipaddress.ip_address(lan) in san.get_values_for_type(x509.IPAddress):
                return cert_path, key_path
        except Exception:
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Cognimemory ({lan})")])
    san = x509.SubjectAlternativeName([
        x509.IPAddress(ipaddress.ip_address(lan)),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        x509.DNSName("localhost"),
    ])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=825))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path
