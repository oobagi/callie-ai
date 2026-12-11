"""Django settings. Every value comes from the environment, loaded from `.env` when present."""

import os
import sys
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
env.read_env(BASE_DIR / ".env")

SECRET_KEY = env.str("SECRET_KEY")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
TESTING = "test" in sys.argv or "PYTEST_VERSION" in os.environ

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.postgres",
    "whitenoise.runserver_nostatic",
    "django.contrib.staticfiles",
    "django_bootstrap5",
    "django_cotton",
    "django_htmx",
    "allauth",
    "allauth.account",
    "procrastinate.contrib.django",
    "oauth2_provider",
    "accounts",
    "catalog",
    "planning",
    "rotation",
    "ai",
]

MIDDLEWARE = [
    # First, so load balancer health checks skip ALLOWED_HOSTS and the HTTPS redirect.
    "config.middleware.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "allauth.account.middleware.AccountMiddleware",
]

# Dev-only tools. They are in requirements-dev.txt, not the production image.
if DEBUG and not TESTING:
    INSTALLED_APPS += ["debug_toolbar", "django_browser_reload"]
    MIDDLEWARE = [
        "debug_toolbar.middleware.DebugToolbarMiddleware",
        *MIDDLEWARE,
        "django_browser_reload.middleware.BrowserReloadMiddleware",
    ]
    INTERNAL_IPS = ["127.0.0.1"]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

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
                "accounts.context_processors.household_display",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
if DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    # Fail fast so /healthz/ answers 503 instead of hanging when the database is down.
    DATABASES["default"].setdefault("OPTIONS", {}).setdefault("connect_timeout", 5)

# Shared by every app server and the worker. Tables: `createcachetable` (entrypoint `migrate`).
SESSION_ENGINE = "django.contrib.sessions.backends.db"
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

# Accounts (django-allauth). Join is our own view; allauth handles login, logout, and reset.
ACCOUNT_ADAPTER = "accounts.adapter.AccountAdapter"
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*"]
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_EMAIL_VERIFICATION = "optional"
ACCOUNT_PREVENT_ENUMERATION = True
ACCOUNT_LOGOUT_ON_GET = False
ACCOUNT_SESSION_REMEMBER = True
ACCOUNT_RATE_LIMITS = {
    "login": "30/m/ip",
    "login_failed": "10/m/ip,5/5m/key",
    "reset_password": "20/m/ip,5/m/key",
    "reset_password_from_key": "20/m/ip",
    "signup": "20/m/ip",
    # Open client registration for connected agents (accounts.views.RegisterClientView).
    "oauth_register": "10/h/ip",
    # Each connected agent's token on /mcp (ai.mcp.views).
    "mcp": "120/m/key",
    "mcp_unknown": "30/m/ip",
}
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "/"
ACCOUNT_LOGOUT_REDIRECT_URL = "/"

# The site's one public URL, no trailing slash. Cloud Run answers on two run.app hosts, so OAuth
# pins one: the issuer, the endpoint URLs in its metadata, and the `/mcp` resource all use it.
SITE_URL = env.str("SITE_URL", default="http://localhost:8000").rstrip("/")
MCP_RESOURCE_URL = f"{SITE_URL}/mcp"

# OAuth for connected agents (docs/ai.md#mcp-server), with django-oauth-toolkit. Clients
# register themselves (RFC 7591), use the code flow with PKCE S256, and bind tokens to `/mcp`.
OAUTH2_PROVIDER = {
    "SCOPES": {"read": "Read your plans", "write": "Change your plans"},
    "DEFAULT_SCOPES": ["read"],
    "PKCE_REQUIRED": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    # Off: DOT leaves `iss` off error redirects, so ChatGPT would read Cancel as a mix-up.
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": False,
    # http only for loopback redirects (Claude Code, Inspector); RegisterClientView checks it.
    "ALLOWED_REDIRECT_URI_SCHEMES": ["https", "http"],
    "ALLOW_LOCALHOST_LOOPBACK": True,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 60 * 60 * 24 * 60,
    "ROTATE_REFRESH_TOKEN": True,
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    # Store only token checksums, and accept bearer tokens only in the header.
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "COMPLIANT_BCP_RFC9700_ACCESS_TOKEN_TRANSPORT": True,
    "DCR_ENABLED": True,
    "DCR_REGISTRATION_PERMISSION_CLASSES": ("oauth2_provider.dcr.AllowAllDCRPermission",),
    "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
    "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
    "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": [
        "none",
        "client_secret_post",
        "client_secret_basic",
    ],
    "OAUTH2_PROTECTED_RESOURCE_NAME": "Callie",
    "OIDC_ISS_ENDPOINT": SITE_URL,
    "OAUTH2_PROTECTED_RESOURCE_IDENTIFIER": MCP_RESOURCE_URL,
}
# DOT's models are swappable; ConnectedAgent's foreign key needs the setting named.
OAUTH2_PROVIDER_APPLICATION_MODEL = "oauth2_provider.Application"

# Background jobs (procrastinate). The queue lives in PostgreSQL; no Redis. Each app's
# `tasks.py` is found automatically; project-wide jobs live in config/tasks.py.
PROCRASTINATE_IMPORT_PATHS = ["config.tasks"]

# AI (docs/ai.md#limits). "test" runs PydanticAI's test model: no keys, no network. Otherwise a
# PydanticAI model name such as "anthropic:claude-haiku-5-5". AI_MODEL runs chat turns;
# AI_PLAN_MODEL runs plan generation and reworks. AI_TEST_DELAY_MS slows each test-model step.
AI_MODEL = env.str("AI_MODEL", default="test")
AI_PLAN_MODEL = env.str("AI_PLAN_MODEL", default=AI_MODEL)
AI_TEST_DELAY_MS = env.int("AI_TEST_DELAY_MS", default=0)
# Per household. The week starts Monday in the household's timezone.
AI_PLANS_PER_WEEK = env.int("AI_PLANS_PER_WEEK", default=5)
AI_WEEKLY_BUDGET_USD = env.str("AI_WEEKLY_BUDGET_USD", default="2.00")
# Per generation run. The timeout stays under the worker's stop timeout so a deploy lets it end.
AI_RUN_REQUEST_LIMIT = env.int("AI_RUN_REQUEST_LIMIT", default=6)
AI_RUN_MAX_OUTPUT_TOKENS = env.int("AI_RUN_MAX_OUTPUT_TOKENS", default=6000)
AI_RUN_TIMEOUT_SECONDS = env.int("AI_RUN_TIMEOUT_SECONDS", default=120)
# Per agent turn.
AI_TURN_REQUEST_LIMIT = env.int("AI_TURN_REQUEST_LIMIT", default=8)
AI_TURN_TOOL_CALLS_LIMIT = env.int("AI_TURN_TOOL_CALLS_LIMIT", default=12)
AI_TURN_TIMEOUT_SECONDS = env.int("AI_TURN_TIMEOUT_SECONDS", default=60)
# Tokens for a whole turn (input and output, every request), and per response. Each request
# resends the tools and context, about 15k tokens on Haiku 5.5 (#32), so 8 requests fit.
AI_TURN_TOKEN_LIMIT = env.int("AI_TURN_TOKEN_LIMIT", default=150000)
AI_TURN_MAX_OUTPUT_TOKENS = env.int("AI_TURN_MAX_OUTPUT_TOKENS", default=1000)

# Password reset email (#61). Resend's HTTP API when RESEND_API_KEY is set (from Secret Manager
# when deployed); otherwise EMAIL_BACKEND, the console locally. Tests swap in locmem.
if RESEND_API_KEY := env.str("RESEND_API_KEY", default="").strip():
    MAILERS = {
        "default": {
            "BACKEND": "config.email.ResendEmailBackend",
            "OPTIONS": {"api_key": RESEND_API_KEY},
        },
    }
else:
    MAILERS = {
        "default": {
            "BACKEND": env.str(
                "EMAIL_BACKEND", default="django.core.mail.backends.console.EmailBackend"
            ),
        },
    }
del RESEND_API_KEY
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="no-reply@callie.jadenwatson.me")
# Reset links are always https, even if a request reached Django as http.
ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"
# Never email addresses with no account: it would let anyone spam any address and burn the
# provider's daily quota. The reset page still responds the same way.
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
ACCOUNT_EMAIL_SUBJECT_PREFIX = ""

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Shared CSS, JS, and images live in the root static/ folder.
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Hashed, compressed files in production; collectstatic runs at image build.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        if DEBUG or TESTING
        else "whitenoise.storage.CompressedManifestStaticFilesStorage"
    },
}

# Hosts, HTTPS, and proxy. Production sets these in the environment; see .env.example.
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
if env.bool("TRUST_X_FORWARDED_PROTO", default=False):
    # Only behind our nginx, which forwards the load balancer's X-Forwarded-Proto.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
SECURE_REDIRECT_EXEMPT = [r"^healthz/$"]
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=not DEBUG)

# Shown on /server_info/. Without INSTANCE_NAME: Cloud Run revision and instance id, else hostname.
INSTANCE_NAME = env.str("INSTANCE_NAME", default="")
GIT_SHA = env.str("GIT_SHA", default="")
# ipwhois.app rate-limits Cloud Run's shared egress IPs (HTTP 429); ipapi.co answers there.
SERVER_GEODATA_URL = env.str("SERVER_GEODATA_URL", default="https://ipapi.co/json/")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", default="INFO")},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
