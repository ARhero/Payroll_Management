"""Local-disk file storage with expiring signed download links (DECISIONS D-058).

For installs without an S3-compatible store (Windows, no Docker). Files live under
FILE_STORAGE_ROOT. `url()` returns `/api/v1/files/<token>/`, where the token is the file name
signed with SECRET_KEY plus a timestamp. Like an S3 pre-signed URL, the token itself is the
permission: the API only hands it out after its own access checks, and it expires after
S3_SIGNED_URL_TTL seconds.

Because the files are served from the app's own origin (not a separate files domain), the view
only renders PDFs, images and the HTML payslip fallback in the browser, the HTML inside a
script-free sandbox. Everything else downloads as an opaque attachment.
"""

from __future__ import annotations

import mimetypes
import posixpath

from django.conf import settings
from django.core import signing
from django.core.files.storage import FileSystemStorage
from django.http import FileResponse, Http404, HttpRequest
from django.urls import reverse
from django.utils.deconstruct import deconstructible

SALT = "payrolls.files.v1"

# Shown in the browser. Anything else is sent as application/octet-stream + attachment.
INLINE_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "text/plain",
    "text/html",
}
# Rendered HTML documents (payslip/letter fallback when WeasyPrint is unavailable) may use inline
# styles and data: images, nothing else; `sandbox` gives them an opaque origin with no scripts.
HTML_POLICY = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"


def link_ttl() -> int:
    return int(getattr(settings, "AWS_QUERYSTRING_EXPIRE", 300))


@deconstructible
class SignedFileSystemStorage(FileSystemStorage):
    def url(self, name: str | None) -> str:
        if not name:
            raise ValueError("This file is not stored.")
        token = signing.dumps(name, salt=SALT, compress=True)
        return reverse("file-download", kwargs={"token": token})


def download(request: HttpRequest, token: str) -> FileResponse:
    """GET /api/v1/files/<token>/ — serve a file named by a valid, unexpired token."""
    try:
        name = signing.loads(token, salt=SALT, max_age=link_ttl())
    except signing.BadSignature:  # also SignatureExpired
        raise Http404("This link is invalid or has expired.") from None
    from django.core.files.storage import default_storage

    if not isinstance(name, str) or not default_storage.exists(name):
        raise Http404("This link is invalid or has expired.")

    filename = posixpath.basename(name)
    guessed, _ = mimetypes.guess_type(filename)
    inline = guessed in INLINE_TYPES
    response = FileResponse(
        default_storage.open(name, "rb"),
        as_attachment=not inline,
        filename=filename,
        content_type=guessed if inline else "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response["Referrer-Policy"] = "no-referrer"
    if guessed in ("text/html", "text/plain"):
        response["Content-Security-Policy"] = HTML_POLICY
    else:
        # PDFs and images: only forbid framing. A `sandbox` or `default-src 'none'` policy (the
        # API default) can stop Chrome's built-in PDF viewer from rendering the file.
        response["Content-Security-Policy"] = "frame-ancestors 'none'"
    return response
