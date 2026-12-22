"""Short-lived TLS for a self-contained loopback rehearsal. No machine trust store changes."""

import hashlib
import os
import shutil
import sqlite3
import ssl
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory


def fresh_profile(profile: Path, der: bytes):
    """Seed one trusted leaf into a NEW, throwaway Chromium profile, never into a user's profile."""
    profile.mkdir()
    root = profile / "Default"
    root.mkdir()
    # Chromium ServerCertificateDatabase v1, CertificateMetadata.trust.trust_type = TRUSTED (3).
    # Only the self-signed, CA:FALSE leaf for 127.0.0.1 is supplied. The browser verifies TLS.
    db = sqlite3.connect(root / "ServerCertificate")
    try:
        with db:
            db.execute("CREATE TABLE meta(key LONGVARCHAR NOT NULL UNIQUE PRIMARY KEY, value LONGVARCHAR)")
            db.executemany("INSERT INTO meta VALUES(?,1)", [("version",), ("last_compatible_version",)])
            db.execute("CREATE TABLE certificates(sha256hash_hex TEXT PRIMARY KEY, der_cert BLOB NOT NULL, "
                       "trust_settings BLOB NOT NULL)")
            db.execute("INSERT INTO certificates VALUES(?,?,?)",
                       (hashlib.sha256(der).hexdigest(), der, bytes.fromhex("0a020803")))
    finally:
        db.close()


@contextmanager
def loopback_certificate(root):
    binary = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/usr/bin/openssl.exe"
    if not binary.is_file():
        binary = shutil.which("openssl")
    if not binary:
        raise RuntimeError("local OpenSSL missing")
    with TemporaryDirectory(prefix="local-tls-", dir=root) as name:
        cert = Path(name) / "server.crt"
        key = Path(name) / "server.key"
        subprocess.run([str(binary), "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-sha256",
                        "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
                        "-addext", "subjectAltName=IP:127.0.0.1",
                        "-addext", "basicConstraints=critical,CA:FALSE",
                        "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
                        "-addext", "extendedKeyUsage=serverAuth"],
                       stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=30)
        der = ssl.PEM_cert_to_DER_cert(cert.read_text("ascii"))
        yield cert, key, der
