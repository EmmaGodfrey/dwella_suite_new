from pathlib import Path

import dj_database_url
from corsheaders.defaults import default_headers
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.validators import validate_email

from .env import env_bool, env_list, load_root_env
from .storage import storage_settings

load_root_env()

BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent

SECRET_KEY = __import__("os").getenv("APP_SECRET_KEY", "dev-only-change-me")
DEBUG = env_bool("APP_DEBUG", False)
APP_ENVIRONMENT = __import__("os").getenv("APP_ENVIRONMENT", "production")
ALPHA_TEST_ENABLED = env_bool("APP_ALPHA_TEST_ENABLED", False)
if ALPHA_TEST_ENABLED and APP_ENVIRONMENT != "test":
    raise ImproperlyConfigured("APP_ALPHA_TEST_ENABLED is restricted to test.")
NATIVE_ADMIN_ENABLED = env_bool("APP_NATIVE_ADMIN_ENABLED", DEBUG)
REQUIRE_ADMIN_MFA = env_bool("APP_REQUIRE_ADMIN_MFA", APP_ENVIRONMENT == "production")
ALLOWED_HOSTS = env_list("APP_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("APP_CSRF_TRUSTED_ORIGINS", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "django_filters",
    "drf_spectacular",
    "rest_framework",
    "rest_framework.authtoken",
    "apps.common",
    "apps.assistant",
    "apps.accounts",
    "apps.organizations",
    "apps.properties",
    "apps.owners",
    "apps.tenants",
    "apps.leases",
    "apps.billing",
    "apps.maintenance",
    "apps.inspections",
    "apps.documents",
    "apps.notifications",
    "apps.reports",
    "apps.audit",
    "apps.outreach",
    "apps.subscriptions",
    "apps.integrations",
    "apps.payments",
    "apps.marketing",
    "apps.scheduler",
    "apps.portal",
    "apps.imports",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "apps.common.middleware.NativeAdminBoundaryMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.notifications.actor_context.NoticeActorMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.common.middleware.SecurityHeadersMiddleware",
    "apps.audit.middleware.RequestAuditContextMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": dj_database_url.config(
        default="sqlite:///" + str(BASE_DIR / "db.sqlite3"),
        conn_max_age=60,
        # Threads keep their own persistent connection; check it before reuse so a
        # database restart surfaces as a reconnect, not a failed request.
        conn_health_checks=True,
    )
}
# A separate connection to the same PostgreSQL database commits mail reservations
# even when a legacy synchronous account-mail caller rolls its own transaction back.
DATABASES["email_quota"] = {**DATABASES["default"], "TEST": {"MIRROR": "default"}}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
# Business dates follow the Zambia beta market; aware timestamps remain UTC in storage.
TIME_ZONE = "Africa/Lusaka"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = __import__("os").getenv("MEDIA_URL", "/media/")
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = storage_settings()
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
EMAIL_BACKEND = __import__("os").getenv(
    "EMAIL_BACKEND",
    "django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = __import__("os").getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(__import__("os").getenv("EMAIL_PORT", "1025"))
EMAIL_HOST_USER = __import__("os").getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = __import__("os").getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", False)
EMAIL_USE_SSL = env_bool("EMAIL_USE_SSL", False)
EMAIL_TIMEOUT = int(__import__("os").getenv("EMAIL_TIMEOUT", "20"))
DEFAULT_FROM_EMAIL = __import__("os").getenv("EMAIL_FROM_ADDRESS", "no-reply@dwella.local")
from .messaging import messaging_settings  # noqa: E402

globals().update(messaging_settings(EMAIL_BACKEND))
if EMAIL_BACKEND in (
    "django.core.mail.backends.smtp.EmailBackend", "apps.common.email_router.EmailBackend"
):
    RUNTIME_MAIL_INNER_BACKEND = EMAIL_BACKEND
    EMAIL_BACKEND = "apps.common.runtime_mail.RuntimeEmailBackend"
# Staging/demo guard: when set, email only reaches these addresses or @domains.
OUTBOUND_EMAIL_ALLOWLIST = env_list("APP_OUTBOUND_EMAIL_ALLOWLIST", "")
TEST_EMAIL_REDIRECT_TO = __import__("os").getenv("TEST_EMAIL_REDIRECT_TO", "").strip()
if TEST_EMAIL_REDIRECT_TO:
    if APP_ENVIRONMENT != "test":
        raise ImproperlyConfigured("TEST_EMAIL_REDIRECT_TO may only be enabled in test.")
    try:
        validate_email(TEST_EMAIL_REDIRECT_TO)
    except ValidationError as error:
        raise ImproperlyConfigured(
            "TEST_EMAIL_REDIRECT_TO must be one valid email address."
        ) from error
if OUTBOUND_EMAIL_ALLOWLIST or TEST_EMAIL_REDIRECT_TO:
    OUTBOUND_INNER_EMAIL_BACKEND = EMAIL_BACKEND
    EMAIL_BACKEND = "apps.common.mail.AllowlistEmailBackend"
FRONTEND_URL = __import__("os").getenv("FRONTEND_URL", "http://localhost:5173")
HANDY_AGENT_SIGNING_SECRET = __import__("os").getenv("HANDY_AGENT_SIGNING_SECRET", "")
HANDY_AGENT_URL = __import__("os").getenv("VITE_HANDY_AGENT_URL", "")
HANDY_AGENT_ALLOWED_ORIGINS = env_list(
    "HANDY_AGENT_ALLOWED_ORIGINS",
    "https://dwella.handyagents.wazabanda.dev,https://dwella.agents.handyagent.chat",
)
APPROVED_EMAIL_SENDERS = env_list("APP_APPROVED_EMAIL_SENDERS", "")
APPROVED_SMS_SENDERS = env_list("APP_APPROVED_SMS_SENDERS", "")
APPROVED_WHATSAPP_TEMPLATES = env_list("APP_APPROVED_WHATSAPP_TEMPLATES", "")
HANDY_AGENT_ISSUER = __import__("os").getenv(
    "HANDY_AGENT_ISSUER", "https://api.dwella.properties"
)
HANDY_AGENT_AUDIENCE = __import__("os").getenv("HANDY_AGENT_AUDIENCE", "handy-agent")
HANDY_AGENT_TOKEN_TTL_SECONDS = int(
    __import__("os").getenv("HANDY_AGENT_TOKEN_TTL_SECONDS", "900")
)

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_SSL_REDIRECT = env_bool("APP_SECURE_SSL_REDIRECT", False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
SESSION_COOKIE_SECURE = env_bool("APP_COOKIE_SECURE", False)
CSRF_COOKIE_SECURE = env_bool("APP_COOKIE_SECURE", False)
CONTENT_SECURITY_POLICY = __import__("os").getenv(
    "CONTENT_SECURITY_POLICY",
    "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
)

CORS_ALLOW_HEADERS = [
    *default_headers,
    "x-dwella-workspace",
    "x-request-id",
    "x-dwella-signing-session",
]

CORS_ALLOWED_ORIGINS = env_list(
    "APP_CORS_ALLOWED_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000",
)

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.common.authentication.WorkspaceSessionAuthentication",
        "apps.common.authentication.WorkspaceTokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "apps.common.responses.EnvelopedJSONRenderer",
    ],
    "EXCEPTION_HANDLER": "apps.common.responses.api_exception_handler",
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardPageNumberPagination",
    "PAGE_SIZE": 50,
    # Without a proxy count DRF keys throttles on the whole X-Forwarded-For
    # header, which a client can prefix with any value to get a fresh limit.
    # With it set, only the address our own proxy appended is trusted.
    "NUM_PROXIES": int(__import__("os").getenv("APP_TRUSTED_PROXY_COUNT") or 0),
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": __import__("os").getenv("THROTTLE_ANON_RATE", "100/hour"),
        # Six dashboard reads plus navigation and polling can exceed 1000/hour.
        # Sensitive writes/rendering retain their independent, lower scopes.
        "user": __import__("os").getenv("THROTTLE_USER_RATE", "6000/hour"),
        "support_session": "10/hour",
        "platform_write": "20/minute",
        "login": __import__("os").getenv("THROTTLE_LOGIN_RATE", "8/minute"),
        "login_ip": __import__("os").getenv("THROTTLE_LOGIN_IP_RATE", "60/minute"),
        "registration": __import__("os").getenv("THROTTLE_REGISTRATION_RATE", "5/hour"),
        "password_reset": __import__("os").getenv("THROTTLE_PASSWORD_RESET_RATE", "3/hour"),
        "password_reset_ip": __import__("os").getenv(
            "THROTTLE_PASSWORD_RESET_IP_RATE", "60/minute"
        ),
        "password_reset_confirm": __import__("os").getenv(
            "THROTTLE_PASSWORD_RESET_CONFIRM_RATE", "10/hour"
        ),
        "two_factor": __import__("os").getenv("THROTTLE_2FA_RATE", "10/minute"),
        "two_factor_ip": __import__("os").getenv("THROTTLE_2FA_IP_RATE", "60/minute"),
        "tenant_invitation_ip": __import__("os").getenv(
            "THROTTLE_INVITATION_IP_RATE", "120/minute"
        ),
        "tenant_invitation_token": __import__("os").getenv(
            "THROTTLE_INVITATION_TOKEN_RATE", "20/hour"
        ),
        "handy_agent_token": __import__("os").getenv(
            "THROTTLE_HANDY_AGENT_TOKEN_RATE", "20/hour"
        ),
        "handy_agent_action": __import__("os").getenv(
            "THROTTLE_HANDY_AGENT_ACTION_RATE", "120/hour"
        ),
        "beta_application": __import__("os").getenv("THROTTLE_BETA_APPLICATION_RATE", "5/hour"),
        "public_configuration": "120/hour",
        "push_token": "60/hour",
        "account_deletion": "10/hour",
    },
}

if REST_FRAMEWORK["NUM_PROXIES"] < 0:
    raise ImproperlyConfigured("APP_TRUSTED_PROXY_COUNT must be zero or a positive integer.")

BETA_REGISTRATION_OPEN = (
    __import__("os").getenv("APP_BETA_REGISTRATION_OPEN", "false").lower() == "true"
)
# Beta applicant emails stay off until real delivery is configured, so nothing is
# marked as sent while EMAIL_BACKEND is still the console. Turning it on later
# catches up any welcome emails that were missed.
BETA_EMAILS_ENABLED = env_bool("APP_BETA_EMAILS_ENABLED", False)
MESSAGING_EMAIL_ENABLED = env_bool("APP_MESSAGING_EMAIL_ENABLED", False)
WHATSAPP_OPERATIONAL_TEMPLATE = __import__("os").getenv("APP_WHATSAPP_OPERATIONAL_TEMPLATE", "")
WHATSAPP_PUBLIC_NUMBER = __import__("os").getenv("APP_WHATSAPP_PUBLIC_NUMBER", "")
SMS_INCOMING_NUMBER = __import__("os").getenv("APP_SMS_INCOMING_NUMBER", "")
# Rolling 24-hour ceiling for notices and reminders. Gmail allows about 500 a day,
# shared with sign-in and signing mail, so stay under it until a mail service is chosen.
MESSAGING_EMAIL_DAILY_LIMIT = int(__import__("os").getenv("APP_MESSAGING_EMAIL_DAILY_LIMIT", "400"))
BETA_OPEN_DATE = __import__("os").getenv("APP_BETA_OPEN_DATE", "2026-11-18")
BETA_EMAIL_REPLY_TO = __import__("os").getenv("APP_BETA_EMAIL_REPLY_TO", "")
MARKETING_SITE_URL = __import__("os").getenv("MARKETING_SITE_URL", "https://dwella.properties")
SUPPORT_EMAIL = __import__("os").getenv("APP_SUPPORT_EMAIL", "eglabs.dev@gmail.com")
SUPPORT_PHONE = __import__("os").getenv("APP_SUPPORT_PHONE", "+260769512818")
LAUNCH_DATE = __import__("os").getenv("APP_LAUNCH_DATE", "2026-12-18")
# Phone notifications through Firebase. Off until a service account is supplied.
PUSH_ENABLED = env_bool("APP_PUSH_ENABLED", False)
FIREBASE_SERVICE_ACCOUNT = __import__("os").getenv("APP_FIREBASE_SERVICE_ACCOUNT", "")
# How long an account with payments, leases or signed records waits before deletion.
ACCOUNT_DELETION_DAYS = int(__import__("os").getenv("APP_ACCOUNT_DELETION_DAYS", "30"))
# While the notice is on, managers see that Dwella is free and when subscriptions are planned.
FREE_TRIAL_NOTICE = env_bool("APP_FREE_TRIAL_NOTICE", True)
SUBSCRIPTION_START_DATE = __import__("os").getenv("APP_SUBSCRIPTION_START_DATE", "2027-01-20")
PUBLIC_API_URL = __import__("os").getenv("PUBLIC_API_URL", "http://localhost:8000")
OPENAPI_SERVER_URL = __import__("os").getenv(
    "OPENAPI_SERVER_URL", PUBLIC_API_URL.removesuffix("/api")
)

SPECTACULAR_SETTINGS = {
    "TITLE": "Dwella Suite API",
    "DESCRIPTION": "Property management APIs for Dwella Suite.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVERS": [{"url": OPENAPI_SERVER_URL}],
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "HandyAgentBearer": {
                "type": "http",
                "scheme": "bearer",
                "bearerFormat": "JWT",
            }
        }
    },
}

# Recurring jobs from apps/scheduler/jobs.py that this environment runs. Empty by
# default so a new job never starts in production until it is listed here.
SCHEDULER_JOBS = env_list("APP_SCHEDULER_JOBS", "")
# Where the backup service writes dumps; the offsite_backups job copies them to S3.
BACKUP_DIR = __import__("os").getenv("APP_BACKUP_DIR", str(BASE_DIR / "backups"))

CELERY_BROKER_URL = __import__("os").getenv("REDIS_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL

# Requested verification codes are separate from optional operational notices.
# Enable only after the authentication template is approved and configured.
WHATSAPP_OTP_ENABLED = env_bool("APP_WHATSAPP_OTP_ENABLED", False)
WHATSAPP_OTP_TEMPLATE = __import__("os").getenv("WHATSAPP_OTP_TEMPLATE", "dwella_verify_number")
WHATSAPP_OTP_LANGUAGE = __import__("os").getenv("WHATSAPP_OTP_LANGUAGE", "en")

# Throttles and rendered document pages must be shared by every gunicorn worker.
# Without an explicit cache URL each process keeps its own in-memory copy.
if __import__("os").getenv("APP_CACHE_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": __import__("os").getenv("APP_CACHE_URL"),
        }
    }

# ZRA Smart Invoice. Dwella has no VSDC yet, so a fake one answers in its
# place; point this at a real client class once ZRA issues the device.
ZRA_VSDC_CLIENT = __import__("os").getenv(
    "ZRA_VSDC_CLIENT", "apps.integrations.zra.client.FakeVsdcClient"
)

# Live credentials never enable collection or debits by themselves.
LENCO_ENVIRONMENT = __import__("os").getenv("LENCO_ENVIRONMENT", "sandbox")
LENCO_PAYMENTS_ENABLED = env_bool("LENCO_PAYMENTS_ENABLED", False)
LENCO_PAYOUTS_ENABLED = env_bool("LENCO_PAYOUTS_ENABLED", False)
# Defaults for the Super Admin card / mobile-money switches (runtime settings override these).
LENCO_CARD_ENABLED = env_bool("LENCO_CARD_ENABLED", True)
LENCO_MOBILE_MONEY_ENABLED = env_bool("LENCO_MOBILE_MONEY_ENABLED", True)
LENCO_ALLOW_UNVERIFIED_DESTINATIONS = env_bool("LENCO_ALLOW_UNVERIFIED_DESTINATIONS", False)
# Legacy: pay each settled collection out on its own. Landlords now withdraw.
LENCO_AUTOMATIC_PAYOUTS = env_bool("LENCO_AUTOMATIC_PAYOUTS", False)
if ALPHA_TEST_ENABLED:
    # External alpha users may create invoices/manual records, but never move money.
    LENCO_PAYMENTS_ENABLED = False
    LENCO_PAYOUTS_ENABLED = False
    LENCO_AUTOMATIC_PAYOUTS = False
# Highest public Lenco transfer fee per amount band (upper bound, fee), reserved
# on top of each withdrawal; Lenco's reported fee is charged up to this.
LENCO_WITHDRAWAL_FEES = {
    "mobile-money": [("1000.00", "12.00"), ("50000.00", "25.00")],
    "bank-account": [("1000.00", "10.00"), ("50000.00", "25.00")],
}
LENCO_WITHDRAWAL_MINIMUM = __import__("os").getenv("LENCO_WITHDRAWAL_MINIMUM", "10.00")
LENCO_DEBIT_ACCOUNT_ID = __import__("os").getenv("LENCO_DEBIT_ACCOUNT_ID", "")
LENCO_PUBLIC_KEY = __import__("os").getenv(f"LENCO_{LENCO_ENVIRONMENT.upper()}_PUBLIC_KEY", "")
LENCO_SECRET_KEY = __import__("os").getenv(f"LENCO_{LENCO_ENVIRONMENT.upper()}_SECRET_KEY", "")
LENCO_EVIDENCE_KEY = __import__("os").getenv("LENCO_EVIDENCE_KEY", "")
LENCO_EVIDENCE_KEY_FALLBACKS = env_list("LENCO_EVIDENCE_KEY_FALLBACKS", "")

# Separate, server-held encryption material for replace-only messaging credentials.
PROVIDER_CREDENTIALS_ENABLED = env_bool("APP_PROVIDER_CREDENTIALS_ENABLED", False)
PROVIDER_CREDENTIAL_ENCRYPTION_KEY = __import__("os").getenv(
    "PROVIDER_CREDENTIAL_ENCRYPTION_KEY", ""
)
PROVIDER_CREDENTIAL_ENCRYPTION_KEY_FALLBACKS = env_list(
    "PROVIDER_CREDENTIAL_ENCRYPTION_KEY_FALLBACKS", ""
)
SMS_ALLOW_DEFAULT_SENDER = env_bool("APP_SMS_ALLOW_DEFAULT_SENDER", False)
