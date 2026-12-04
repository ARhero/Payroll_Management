import base64
import hashlib

from .base import *
from .base import BLIND_INDEX_KEY, FIELD_ENCRYPTION_KEYS, SECRET_KEY, env

DEBUG = True
ALLOWED_HOSTS = ["*"]
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=["http://localhost:5173"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=["http://localhost:5173"])
AUTH_COOKIE_SECURE = False

# Dev convenience only: derive PII keys from SECRET_KEY when none are configured.
if not FIELD_ENCRYPTION_KEYS:
    FIELD_ENCRYPTION_KEYS = [
        base64.urlsafe_b64encode(
            hashlib.sha256(f"dev-fernet:{SECRET_KEY}".encode()).digest()
        ).decode()
    ]
if not BLIND_INDEX_KEY:
    BLIND_INDEX_KEY = f"dev-blind-index:{SECRET_KEY}"

# dev: sign-up on (emails go to Mailpit under docker compose)
SIGNUP_ENABLED = env.bool("SIGNUP_ENABLED", default=True)
