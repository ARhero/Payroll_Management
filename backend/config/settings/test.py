"""Test settings: no external services required except Postgres (DATABASE_URL)."""

import os

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-not-secret-but-long-enough-for-hs256")
os.environ.setdefault("DATABASE_URL", "postgres://payrolls:payrolls@localhost:5432/payrolls")

from .base import *

DEBUG = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # speed; tests only
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
# a local run under these settings can set EMAIL_BACKEND=...console.EmailBackend to see links
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend")
SIGNUP_ENABLED = os.environ.get("SIGNUP_ENABLED", "true").lower() == "true"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
FIELD_ENCRYPTION_KEYS = ["VGVzdEtleVRlc3RLZXlUZXN0S2V5VGVzdEtleTEyMzQ="]
BLIND_INDEX_KEY = "test-blind-index-key"
AUTH_COOKIE_SECURE = False
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    "DEFAULT_THROTTLE_RATES": {
        "login": "1000/min",
        "anon": "1000/min",
        "public": "1000/min",
        "signup": "1000/min",
    },
}
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
PDF_BACKEND = "html"
