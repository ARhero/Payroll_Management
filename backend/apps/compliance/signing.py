"""Digital-signature hook for Form 16 (D-039).

`settings.FORM16_SIGNER` names a callable `sign(content: bytes, content_type: str)` returning
`(signed_bytes, status)` where status is "signed" or "failed". The default leaves files
unsigned; a deployment plugs in its DSC / e-sign provider without code changes here.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.utils.module_loading import import_string

Signer = Callable[[bytes, str], tuple[bytes, str]]


def no_signature(content: bytes, content_type: str) -> tuple[bytes, str]:
    return content, "unsigned"


def sign(content: bytes, content_type: str) -> tuple[bytes, str]:
    signer: Signer = import_string(
        getattr(settings, "FORM16_SIGNER", "apps.compliance.signing.no_signature")
    )
    try:
        signed, status = signer(content, content_type)
    except Exception:  # a failing signer must not lose the generated document
        return content, "failed"
    return signed, status
