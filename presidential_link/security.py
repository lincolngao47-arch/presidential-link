from __future__ import annotations

import hashlib
import hmac
import secrets
import ssl
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from .paths import read_json, write_private


def tls_identity(directory: Path, name: str) -> tuple[ssl.SSLContext, str]:
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    cert_path, key_path = directory / "certificate.pem", directory / "private-key.pem"
    if not cert_path.exists() or not key_path.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name[:64])])
        now = datetime.now(UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        for path, data in [
            (
                key_path,
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ),
            ),
            (cert_path, cert.public_bytes(serialization.Encoding.PEM)),
        ]:
            with path.open("wb") as out:
                path.chmod(0o600)
                out.write(data)
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path, key_path)
    return context, cert.fingerprint(hashes.SHA256()).hex()


class Trust:
    def __init__(self, directory: Path):
        self.path = directory / "trusted-controllers.json"
        self.records = read_json(self.path)
        self.pair_code = ""
        self.pair_expires = 0.0
        self.attempts = defaultdict(deque)

    def open_pairing(self) -> str:
        self.pair_code = secrets.token_urlsafe(18)
        self.pair_expires = time.monotonic() + 600
        return self.pair_code

    def pair(self, code: str, name: str, address: str) -> dict:
        now = time.monotonic()
        attempts = self.attempts[address]
        while attempts and attempts[0] < now - 60:
            attempts.popleft()
        if len(attempts) >= 5:
            raise PermissionError("Too many pairing attempts. Wait one minute.")
        attempts.append(now)
        if not self.pair_code or now > self.pair_expires or not hmac.compare_digest(code, self.pair_code):
            raise PermissionError("Pairing code is incorrect, expired, or already used")
        token, identity = secrets.token_urlsafe(32), secrets.token_hex(12)
        self.records[identity] = {
            "name": name[:100],
            "hash": hashlib.sha256(token.encode()).hexdigest(),
            "created": datetime.now(UTC).isoformat(),
        }
        write_private(self.path, self.records)
        self.pair_code = ""
        return {"token": token, "client_id": identity}

    def authenticate(self, token: str) -> str | None:
        self.records = read_json(self.path)
        digest = hashlib.sha256(token.encode()).hexdigest()
        for identity, record in self.records.items():
            if hmac.compare_digest(digest, record["hash"]):
                return identity
        return None

    def revoke(self, identity: str) -> None:
        self.records.pop(identity, None)
        write_private(self.path, self.records)

    def revoke_all(self) -> None:
        self.records.clear()
        write_private(self.path, self.records)


def pretty_fingerprint(fingerprint: str) -> str:
    return ":".join(fingerprint[i : i + 2].upper() for i in range(0, len(fingerprint), 2))
