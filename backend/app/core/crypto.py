"""Encryption primitives.

* Files: envelope encryption. Each file gets a random 256-bit data key; content is
  AES-256-GCM encrypted with it; the data key is wrapped with the active master
  key (AES-256-GCM, AAD = key id). Deleting the wrapped key crypto-shreds a file.
* Sensitive fields (national id, address ...): AES-256-GCM with a field key derived
  from the master key via HKDF.
* Keyed hashes (HMAC-SHA256) for uniqueness checks on encrypted fields.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..config import settings


def _derive(info: bytes, key_id: str | None = None) -> bytes:
    master = settings.master_keys[key_id or settings.active_key_id]
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"nacdw-eims", info=info).derive(master)


# ---------------------------------------------------------------- files ------
def encrypt_blob(data: bytes) -> tuple[bytes, str, str]:
    """Return (ciphertext_with_nonce, wrapped_data_key_b64, key_id)."""
    dek = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ct = AESGCM(dek).encrypt(nonce, data, None)
    kid = settings.active_key_id
    kek = _derive(b"file-kek", kid)
    wnonce = os.urandom(12)
    wrapped = wnonce + AESGCM(kek).encrypt(wnonce, dek, kid.encode())
    return nonce + ct, base64.b64encode(wrapped).decode(), kid


def decrypt_blob(blob: bytes, wrapped_b64: str, key_id: str) -> bytes:
    kek = _derive(b"file-kek", key_id)
    wrapped = base64.b64decode(wrapped_b64)
    dek = AESGCM(kek).decrypt(wrapped[:12], wrapped[12:], key_id.encode())
    return AESGCM(dek).decrypt(blob[:12], blob[12:], None)


# ---------------------------------------------------------------- fields -----
def encrypt_field(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    kid = settings.active_key_id
    nonce = os.urandom(12)
    ct = AESGCM(_derive(b"field", kid)).encrypt(nonce, value.encode("utf-8"), b"field")
    return f"{kid}:{base64.b64encode(nonce + ct).decode()}"


def decrypt_field(token: str | None) -> str | None:
    if not token:
        return None
    kid, b64 = token.split(":", 1)
    raw = base64.b64decode(b64)
    return AESGCM(_derive(b"field", kid)).decrypt(raw[:12], raw[12:], b"field").decode("utf-8")


def keyed_hash(value: str) -> str:
    return hmac.new(_derive(b"lookup-hash"), value.strip().encode("utf-8"), hashlib.sha256).hexdigest()


def audit_key() -> bytes:
    return _derive(b"audit-chain")


def sign(data: bytes, purpose: bytes = b"sign") -> str:
    return hmac.new(_derive(purpose), data, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- tokens -----
def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


_B32 = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I to avoid misreading


def human_ref(length: int = 12) -> str:
    return "".join(secrets.choice(_B32) for _ in range(length))
