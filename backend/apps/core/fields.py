"""Custom model fields: money and field-level encrypted PII (DECISIONS D-005)."""

from __future__ import annotations

import hashlib
import hmac
from functools import lru_cache
from typing import Any

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


class MoneyField(models.DecimalField):
    """NUMERIC(14,2). Never store money as float."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("max_digits", 14)
        kwargs.setdefault("decimal_places", 2)
        super().__init__(*args, **kwargs)

    def deconstruct(self) -> Any:
        name, path, args, kwargs = super().deconstruct()
        kwargs.pop("max_digits", None)
        kwargs.pop("decimal_places", None)
        return name, path, args, kwargs


@lru_cache(maxsize=1)
def _fernet(keys: tuple[str, ...]) -> MultiFernet:
    if not keys:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS is not configured")
    return MultiFernet([Fernet(k.encode()) for k in keys])


def get_fernet() -> MultiFernet:
    return _fernet(tuple(settings.FIELD_ENCRYPTION_KEYS))


def encrypt_str(value: str) -> str:
    return get_fernet().encrypt(value.encode()).decode()


def decrypt_str(token: str) -> str:
    try:
        return get_fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:  # wrong key or tampered data: never return garbage
        raise ValueError("cannot decrypt field value") from exc


class EncryptedTextField(models.TextField):
    """Transparently encrypts on write and decrypts on read. Not searchable: pair with a
    blind-index column (see `blind_index`) when lookups or uniqueness are needed."""

    description = "Fernet-encrypted text"

    def from_db_value(self, value: str | None, expression: Any, connection: Any) -> str | None:
        if value is None or value == "":
            return value
        return decrypt_str(value)

    def get_prep_value(self, value: Any) -> str | None:
        value = super().get_prep_value(value)
        if value is None or value == "":
            return value
        return encrypt_str(str(value))


def normalize_identifier(value: str) -> str:
    return "".join(value.split()).upper()


def blind_index(value: str | None, purpose: str) -> str | None:
    """Keyed HMAC of a normalised identifier, for equality lookups on encrypted data."""
    if not value:
        return None
    key = settings.BLIND_INDEX_KEY
    if not key:
        raise ImproperlyConfigured("BLIND_INDEX_KEY is not configured")
    message = f"{purpose}:{normalize_identifier(value)}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def mask(value: str | None, visible: int = 4, char: str = "X") -> str | None:
    """'ABCDE1234F' -> 'XXXXXX234F'. Short values are fully masked."""
    if not value:
        return value
    if len(value) <= visible:
        return char * len(value)
    return char * (len(value) - visible) + value[-visible:]
