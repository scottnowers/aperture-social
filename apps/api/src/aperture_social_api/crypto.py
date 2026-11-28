"""Envelope encryption for connected-account credentials.

Each value gets its own random data key (AES-256-GCM). The data key is wrapped
by the KMS `tokens` key and stored beside the ciphertext, so a database dump
alone is useless and disabling the KMS key makes every credential unreadable.

Blob layout: version(1) | len(wrapped key)(2) | wrapped key | nonce(12) | ciphertext
"""

import hashlib
import json
import os
import struct
from typing import Any, Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import Settings

_VERSION = 1


class KeyWrapper(Protocol):
    async def wrap(self, key: bytes, context: bytes) -> bytes: ...
    async def unwrap(self, wrapped: bytes, context: bytes) -> bytes: ...


class KmsWrapper:
    def __init__(self, key_name: str) -> None:
        from google.cloud import kms_v1

        self._key = key_name
        self._client = kms_v1.KeyManagementServiceAsyncClient()

    async def wrap(self, key: bytes, context: bytes) -> bytes:
        response = await self._client.encrypt(
            request={"name": self._key, "plaintext": key, "additional_authenticated_data": context}
        )
        return response.ciphertext

    async def unwrap(self, wrapped: bytes, context: bytes) -> bytes:
        response = await self._client.decrypt(
            request={
                "name": self._key,
                "ciphertext": wrapped,
                "additional_authenticated_data": context,
            }
        )
        return response.plaintext


class LocalWrapper:
    """Development and tests only: wraps with a key from LOCAL_TOKENS_KEY."""

    def __init__(self, secret: str) -> None:
        self._aes = AESGCM(hashlib.sha256(secret.encode()).digest())

    async def wrap(self, key: bytes, context: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aes.encrypt(nonce, key, context)

    async def unwrap(self, wrapped: bytes, context: bytes) -> bytes:
        return self._aes.decrypt(wrapped[:12], wrapped[12:], context)


_wrapper: KeyWrapper | None = None


def get_wrapper(settings: Settings) -> KeyWrapper:
    global _wrapper
    if _wrapper is None:
        if settings.tokens_kms_key:
            _wrapper = KmsWrapper(settings.tokens_kms_key)
        elif settings.local_tokens_key:
            _wrapper = LocalWrapper(settings.local_tokens_key)
        else:
            raise RuntimeError("No token encryption key is configured")
    return _wrapper


def set_wrapper(wrapper: KeyWrapper | None) -> None:
    global _wrapper
    _wrapper = wrapper


async def seal(settings: Settings, value: Any, context: str) -> bytes:
    """Encrypt a JSON-serialisable value. `context` binds it to its row."""
    aad = context.encode()
    key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, json.dumps(value).encode(), aad)
    wrapped = await get_wrapper(settings).wrap(key, aad)
    return struct.pack(">BH", _VERSION, len(wrapped)) + wrapped + nonce + ciphertext


async def unseal(settings: Settings, blob: bytes, context: str) -> Any:
    aad = context.encode()
    version, wrapped_len = struct.unpack(">BH", blob[:3])
    if version != _VERSION:
        raise ValueError(f"Unknown credential format {version}")
    wrapped = blob[3 : 3 + wrapped_len]
    nonce = blob[3 + wrapped_len : 15 + wrapped_len]
    ciphertext = blob[15 + wrapped_len :]
    key = await get_wrapper(settings).unwrap(wrapped, aad)
    return json.loads(AESGCM(key).decrypt(nonce, ciphertext, aad))
