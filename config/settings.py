"""Environment-driven settings. PostgreSQL is required in every environment."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)


def required(name):
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("<"):
        raise ImproperlyConfigured(f"Set {name} to a non-placeholder environment value.")
    return value


def boolean(name, default="false"):
    value = os.environ.get(name, default).strip().lower()
    if value not in {"true", "false"}:
        raise ImproperlyConfigured(f"{name} must be true or false.")
    return value == "true"


def integer(name, default, minimum, maximum):
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None
    if not minimum <= value <= maximum:
        raise ImproperlyConfigured(f"{name} is outside its supported range.")
    return value


SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = boolean("DJANGO_DEBUG")
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if host.strip()]
if not DEBUG and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Set explicit DJANGO_ALLOWED_HOSTS with DEBUG=false.")

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "allauth", "allauth.account", "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    "core.apps.CoreConfig",
    "accounts.apps.AccountsConfig",
    "skills.apps.SkillsConfig",
    "barters.apps.BartersConfig",
    "credits.apps.CreditsConfig",
    "reviews.apps.ReviewsConfig",
    "notifications.apps.NotificationsConfig",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "accounts.middleware.VerificationAccessMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "notifications.context_processors.unread_notifications",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": required("POSTGRES_DB"), "USER": required("POSTGRES_USER"),
    "PASSWORD": required("POSTGRES_PASSWORD"), "HOST": required("POSTGRES_HOST"),
    "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    "OPTIONS": {"sslmode": os.environ.get("POSTGRES_SSLMODE", "prefer"), "connect_timeout": 5},
}}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in ["UserAttributeSimilarityValidator", "MinimumLengthValidator",
                 "CommonPasswordValidator", "NumericPasswordValidator"]
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "accounts:login"
AUTHENTICATION_BACKENDS = [
    "accounts.backends.VerificationStateBackend",
    # Keep the original path: Django rejects existing sessions if it is removed.
    "django.contrib.auth.backends.ModelBackend",
]
LOGIN_REDIRECT_URL = "accounts:dashboard"
LOGOUT_REDIRECT_URL = "core:home"

# Only the Google code-flow routes are exposed; manual authentication remains ours.
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
ACCOUNT_ADAPTER = "accounts.google_auth.SkillSwapAccountAdapter"
SOCIALACCOUNT_ADAPTER = "accounts.google_auth.SkillSwapSocialAdapter"
ACCOUNT_EMAIL_VERIFICATION = "none"  # M25 enforces local verification independently.
ACCOUNT_SIGNUP_FIELDS = ["username*", "email*"]
ACCOUNT_LOGIN_METHODS = {"username"}
ACCOUNT_SIGNUP_REDIRECT_URL = "accounts:dashboard"
SOCIALACCOUNT_EMAIL_VERIFICATION = "none"  # Strict OIDC verification below, never OTP bypass.
SOCIALACCOUNT_EMAIL_AUTHENTICATION = False
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = False
SOCIALACCOUNT_STORE_TOKENS = False
SOCIALACCOUNT_LOGIN_ON_GET = False
SOCIALACCOUNT_PROVIDERS = {"google": {
    "SCOPE": ["openid", "email", "profile"],
    "AUTH_PARAMS": {"access_type": "online"},
    "OAUTH_PKCE_ENABLED": True,
    "FETCH_USERINFO": False,
    "APPS": [{"client_id": GOOGLE_OAUTH_CLIENT_ID, "secret": GOOGLE_OAUTH_CLIENT_SECRET, "key": ""}],
}}

# Non-network by default; SMTP requires an explicit private environment setting.
# Locmem neither transmits messages nor prints OTPs/reset links to the console.
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = integer("EMAIL_PORT", 587, 1, 65535)
EMAIL_USE_TLS = boolean("EMAIL_USE_TLS", "true")
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "SkillSwap <noreply@example.invalid>")
EMAIL_TIMEOUT = integer("EMAIL_TIMEOUT", 10, 1, 120)
PASSWORD_RESET_TIMEOUT = 3600
PUBLIC_BASE_URL = os.environ.get("DJANGO_PUBLIC_URL", "http://127.0.0.1:8001").rstrip("/")
_public_url = urlsplit(PUBLIC_BASE_URL)
if (_public_url.scheme not in {"http", "https"} or not _public_url.hostname
        or _public_url.username or _public_url.password or _public_url.query or _public_url.fragment
        or _public_url.path or (not DEBUG and _public_url.scheme != "https")):
    raise ImproperlyConfigured("DJANGO_PUBLIC_URL must be a trusted origin (HTTPS in production).")

# Production requires HTTPS; the development server is not a production server.
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
