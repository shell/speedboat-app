"""AES-256-GCM sealing of secrets at rest, bound to their row via AAD.

This is the single place encryption happens. The interface (encrypt/decrypt
of a ``Sealed`` triple tagged with ``kek_version``) is deliberately small so
the master key can later be replaced by a KMS-backed implementation.
"""

import base64
import binascii
import os
from dataclasses import dataclass, field
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# DEV ONLY: committed, publicly known. Never use outside local development.
DEV_KEY_ENCRYPTION_KEY = base64.b64encode(b"speedboat-DEV-ONLY-not-secret-ke").decode()

_NONCE_BYTES = 12


class DecryptError(Exception):
    """Authentication failed (wrong key, AAD or tampered data)."""


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes = field(repr=False)
    nonce: bytes = field(repr=False)
    kek_version: int


class SecretCipher:
    def __init__(self, master_key_b64: str, version: int = 1):
        try:
            key = base64.b64decode(master_key_b64, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("master key must be base64 of exactly 32 bytes") from None
        if len(key) != 32:
            raise ValueError("master key must be base64 of exactly 32 bytes")
        self._aead = AESGCM(key)
        self._version = version

    def __repr__(self) -> str:
        return f"SecretCipher(version={self._version})"

    def encrypt(self, plaintext: str, *, aad: bytes) -> Sealed:
        nonce = os.urandom(_NONCE_BYTES)
        ct = self._aead.encrypt(nonce, plaintext.encode("utf-8"), aad)
        return Sealed(ciphertext=ct, nonce=nonce, kek_version=self._version)

    def decrypt(self, sealed: Sealed, *, aad: bytes) -> str:
        if sealed.kek_version != self._version:
            raise DecryptError("unsupported kek_version")
        try:
            return self._aead.decrypt(sealed.nonce, sealed.ciphertext, aad).decode("utf-8")
        except (InvalidTag, ValueError):
            raise DecryptError("decryption failed") from None


def key_aad(org_id: UUID, key_id: UUID) -> bytes:
    return org_id.bytes + key_id.bytes


def session_aad(id_hash: bytes) -> bytes:
    return b"session:" + id_hash
