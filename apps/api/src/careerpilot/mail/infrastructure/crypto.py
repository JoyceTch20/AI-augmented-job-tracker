"""Envelope encryption for OAuth tokens (AES-256-GCM, ADR-0017).

Each seal uses a fresh random data key. The data key is wrapped by a master key from
`CP_TOKEN_KEYS`. Both layers bind the user id and provider as associated data, so a row's
ciphertext copied onto another user's row does not decrypt.

Layout of each blob: 12-byte nonce || ciphertext-with-tag.
"""

import base64
import binascii
import os
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from careerpilot.mail.domain.connections import Sealed

NONCE = 12
KEY_ID_PATTERN = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-_")


class TokenKeyError(ValueError):
    """The configured keys are malformed, or a ciphertext names an unknown key."""


class TokenDecryptError(Exception):
    """The ciphertext is not valid for this user, provider and key."""


def parse_keys(spec: str) -> list[tuple[str, bytes]]:
    """`id:base64key[,id:base64key...]`. The first key encrypts; all of them decrypt."""
    keys: list[tuple[str, bytes]] = []
    for part in (p.strip() for p in spec.split(",")):
        if not part:
            continue
        key_id, sep, encoded = part.partition(":")
        if not sep or not key_id or len(key_id) > 40 or set(key_id) - KEY_ID_PATTERN:
            raise TokenKeyError("each key must look like id:base64 (id: a-z, 0-9, - or _)")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TokenKeyError(f"key {key_id!r} is not valid base64") from exc
        if len(raw) != 32:
            raise TokenKeyError(f"key {key_id!r} must be 32 bytes (AES-256)")
        keys.append((key_id, raw))
    if len({k for k, _ in keys}) != len(keys):
        raise TokenKeyError("duplicate key ids")
    return keys


def _aad(user_id: UUID, provider: str, layer: str) -> bytes:
    return f"careerpilot:{layer}:{provider}:{user_id}".encode()


def _encrypt(key: bytes, plaintext: bytes, aad: bytes) -> bytes:
    nonce = os.urandom(NONCE)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def _decrypt(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) <= NONCE:
        raise TokenDecryptError("ciphertext too short")
    try:
        return AESGCM(key).decrypt(blob[:NONCE], blob[NONCE:], aad)
    except InvalidTag as exc:
        raise TokenDecryptError("ciphertext does not match") from exc


class EnvelopeCipher:
    def __init__(self, keys: list[tuple[str, bytes]]) -> None:
        self._keys = dict(keys)
        self._current = keys[0][0] if keys else None

    @classmethod
    def from_spec(cls, spec: str | None) -> "EnvelopeCipher":
        return cls(parse_keys(spec) if spec else [])

    @property
    def enabled(self) -> bool:
        return self._current is not None

    def seal(self, user_id: UUID, provider: str, plaintext: bytes) -> Sealed:
        if self._current is None:
            raise TokenKeyError("no token encryption key configured")
        data_key = AESGCM.generate_key(bit_length=256)
        return Sealed(
            ciphertext=_encrypt(data_key, plaintext, _aad(user_id, provider, "data")),
            wrapped_key=_encrypt(
                self._keys[self._current], data_key, _aad(user_id, provider, "key")
            ),
            key_id=self._current,
        )

    def open(self, user_id: UUID, provider: str, sealed: Sealed) -> bytes:
        master = self._keys.get(sealed.key_id)
        if master is None:
            raise TokenKeyError(f"unknown token key id {sealed.key_id!r}")
        data_key = _decrypt(master, sealed.wrapped_key, _aad(user_id, provider, "key"))
        return _decrypt(data_key, sealed.ciphertext, _aad(user_id, provider, "data"))
