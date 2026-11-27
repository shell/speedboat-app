import base64
import uuid

import pytest

from app.keys.crypto import (
    DEV_KEY_ENCRYPTION_KEY,
    DecryptError,
    Sealed,
    SecretCipher,
    key_aad,
    session_aad,
)

PLAINTEXT = "psk-mock-mockkey"


def cipher() -> SecretCipher:
    return SecretCipher(DEV_KEY_ENCRYPTION_KEY)


def test_round_trip():
    org, key = uuid.uuid4(), uuid.uuid4()
    sealed = cipher().encrypt(PLAINTEXT, aad=key_aad(org, key))
    assert sealed.kek_version == 1
    assert len(sealed.nonce) == 12
    assert cipher().decrypt(sealed, aad=key_aad(org, key)) == PLAINTEXT


def test_wrong_aad_fails():
    a, b, k = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sealed = cipher().encrypt(PLAINTEXT, aad=key_aad(a, k))
    with pytest.raises(DecryptError):
        cipher().decrypt(sealed, aad=key_aad(b, k))


def test_tampered_ciphertext_fails():
    aad = session_aad(b"h" * 32)
    sealed = cipher().encrypt(PLAINTEXT, aad=aad)
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]
    bad = Sealed(flipped, sealed.nonce, sealed.kek_version)
    with pytest.raises(DecryptError):
        cipher().decrypt(bad, aad=aad)


def test_nonce_is_unique_per_call():
    aad = b"x"
    nonces = {cipher().encrypt(PLAINTEXT, aad=aad).nonce for _ in range(50)}
    assert len(nonces) == 50


def test_rejects_short_master_key():
    with pytest.raises(ValueError):
        SecretCipher(base64.b64encode(b"short").decode())
    with pytest.raises(ValueError):
        SecretCipher("not base64!!")


def test_ciphertext_does_not_contain_plaintext():
    sealed = cipher().encrypt(PLAINTEXT, aad=b"x")
    assert PLAINTEXT.encode() not in sealed.ciphertext


def test_repr_and_errors_leak_nothing():
    sealed = cipher().encrypt(PLAINTEXT, aad=b"x")
    assert sealed.ciphertext.hex() not in repr(sealed)
    with pytest.raises(DecryptError) as ei:
        cipher().decrypt(sealed, aad=b"y")
    assert PLAINTEXT not in str(ei.value) and PLAINTEXT not in repr(ei.value)


def test_aad_helpers():
    o, k = uuid.uuid4(), uuid.uuid4()
    assert key_aad(o, k) == o.bytes + k.bytes
    assert session_aad(b"ab") == b"session:ab"
