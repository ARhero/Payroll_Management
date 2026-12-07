"""Base settings shared by every environment. Secrets and hosts come from the environment."""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

# --------------------------------------------------------------------------- apps
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "django.contrib.humanize",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "django_filters",
    "corsheaders",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_celery_beat",
]
LOCAL_APPS = [
    "apps.core",
    "apps.org",
    "apps.employees",
    "apps.attendance",
    "apps.leave",
    "apps.recruitment",
    "apps.onboarding",
    "apps.exit",
    "apps.performance",
    "apps.training",
    "apps.travel",
    "apps.assets",
    "apps.helpdesk",
    "apps.policies",
    "apps.letters",
    "apps.payroll",
    "apps.tax",
    "apps.statutory",
    "apps.compliance",
    "apps.reports",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

AUTH_USER_MODEL = "core.User"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "apps.core.middleware.RequestContextMiddleware",
    "apps.core.middleware.ApiSecurityHeadersMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# --------------------------------------------------------------------------- database
DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = False
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --------------------------------------------------------------------------- auth
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --------------------------------------------------------------------------- i18n / time
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

# --------------------------------------------------------------------------- static / files
STATIC_URL = "static/"
MEDIA_URL = "/media/"
STATIC_ROOT = BASE_DIR / "staticfiles"

AWS_ACCESS_KEY_ID = env("S3_ACCESS_KEY", default="")
AWS_SECRET_ACCESS_KEY = env("S3_SECRET_KEY", default="")
AWS_STORAGE_BUCKET_NAME = env("S3_BUCKET", default="payrolls")
AWS_S3_ENDPOINT_URL = env("S3_ENDPOINT_URL", default=None)
AWS_S3_REGION_NAME = env("S3_REGION", default="ap-south-1")
AWS_DEFAULT_ACL = None
AWS_QUERYSTRING_AUTH = True  # private objects, pre-signed URLs only
AWS_QUERYSTRING_EXPIRE = env.int("S3_SIGNED_URL_TTL", default=300)
# FILE_STORAGE: "s3" (MinIO/S3, pre-signed URLs; the Docker setups) or "local" (a folder on this
# server, signed expiring links served by the API; the Windows installs without Docker, D-058).
FILE_STORAGE = env("FILE_STORAGE", default="s3")
FILE_STORAGE_ROOT = env("FILE_STORAGE_ROOT", default=str(BASE_DIR / "media"))
if FILE_STORAGE == "local":
    _default_storage = {
        "BACKEND": "apps.core.storage.SignedFileSystemStorage",
        "OPTIONS": {"location": FILE_STORAGE_ROOT},
    }
else:
    _default_storage = {"BACKEND": "storages.backends.s3.S3Storage"}
STORAGES = {
    "default": _default_storage,
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

# --------------------------------------------------------------------------- DRF / API
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.core.authentication.TenantJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.api.pagination.StandardPagination",
    "EXCEPTION_HANDLER": "apps.core.api.base.exception_handler",
    "PAGE_SIZE": 50,
    "COERCE_DECIMAL_TO_STRING": True,
    "DATE_FORMAT": "%Y-%m-%d",
    "DEFAULT_THROTTLE_RATES": {
        "login": "10/min",
        "anon": "60/min",
        "public": "30/min",
        "signup": "10/hour",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=10)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Payrolls API",
    "DESCRIPTION": "HRMS, Payroll, Statutory Compliance and ESS API (India).",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
}

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# --------------------------------------------------------------------------- celery
CELERY_BROKER_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "apps.payroll.tasks.*": {"queue": "payroll"},
    "apps.reports.tasks.*": {"queue": "reports"},
    "apps.core.tasks.send_*": {"queue": "mail"},
}
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_BEAT_SCHEDULE = {
    "sync-job-assignments": {
        "task": "apps.employees.tasks.sync_job_assignments",
        "schedule": 60 * 60,  # hourly; idempotent, applies rows effective today
    },
    "process-recent-attendance": {
        "task": "apps.attendance.tasks.process_recent_days",
        "schedule": 60 * 60,  # hourly; marks absences once a day has passed
    },
    "leave-accruals": {
        "task": "apps.leave.tasks.run_due_accruals",
        "schedule": 6 * 60 * 60,  # acts only on the 1st of a month; idempotent
    },
    "helpdesk-auto-close": {
        "task": "apps.helpdesk.tasks.auto_close_resolved",
        "schedule": 6 * 60 * 60,  # closes resolved tickets past the company's auto-close days
    },
}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": env("REDIS_URL", default="redis://localhost:6379/0"),
    }
}

# --------------------------------------------------------------------------- email
EMAIL_BACKEND = env("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=1025)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@payrolls.local")

# --------------------------------------------------------------------------- auth policy
AUTH_MAX_FAILED_LOGINS = env.int("AUTH_MAX_FAILED_LOGINS", default=5)
AUTH_LOCKOUT_MINUTES = env.int("AUTH_LOCKOUT_MINUTES", default=15)
AUTH_REFRESH_COOKIE = "pr_refresh"
AUTH_COOKIE_PATH = "/api/v1/auth/"
AUTH_COOKIE_SECURE = env.bool("AUTH_COOKIE_SECURE", default=True)
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # seconds; also used for new-employee invite links
FRONTEND_URL = env("FRONTEND_URL", default="http://localhost:5173")
# Self-service sign-up (D-057): anyone can create an organisation after verifying their email.
# Off by default; turn on for a hosted service, leave off for a single-company install.
SIGNUP_ENABLED = env.bool("SIGNUP_ENABLED", default=False)
SIGNUP_LINK_TTL_HOURS = env.int("SIGNUP_LINK_TTL_HOURS", default=24)
TRUST_X_FORWARDED_FOR = env.bool("TRUST_X_FORWARDED_FOR", default=False)
OTP_TOTP_ISSUER = "Payrolls"
ATTENDANCE_REGULARIZATION_DAYS = env.int("ATTENDANCE_REGULARIZATION_DAYS", default=30)
# Form 16 digital signature: dotted path to `sign(content, content_type) -> (bytes, status)`
FORM16_SIGNER = env("FORM16_SIGNER", default="apps.compliance.signing.no_signature")
# "weasyprint" (Docker/production) or "html" where Pango/GTK is missing (D-032)
PDF_BACKEND = env("PDF_BACKEND", default="weasyprint")

# --------------------------------------------------------------------------- PII encryption
# Comma-separated Fernet keys; the first encrypts, all decrypt (rotation). See DECISIONS D-005.
FIELD_ENCRYPTION_KEYS = env.list("FIELD_ENCRYPTION_KEYS", default=[])
BLIND_INDEX_KEY = env("BLIND_INDEX_KEY", default="")

# --------------------------------------------------------------------------- logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
