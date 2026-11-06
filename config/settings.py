"""Environment-driven settings. PostgreSQL is required in every environment."""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.http.request import split_domain_port
from dotenv import load_dotenv

from config.render import render_origin_defaults

BASE_DIR = Path(__file__).resolve().parent.parent
_explicit_database_env = all(os.environ.get(name, "").strip() and not os.environ[name].strip().startswith("<")
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST"))
try:
    # Child processes must inherit the same Render defaults before dotenv can fill them.
    for _name, _value in render_origin_defaults(os.environ).items():
        os.environ.setdefault(_name, _value)
except ValueError as error:
    raise ImproperlyConfigured(str(error)) from None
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


def origin(value, name, *, https_only=False):
    """Validate an explicit origin without credentials, wildcards or paths."""
    value = value.rstrip("/")
    try:
        parsed = urlsplit(value)
        parsed.port  # Validate malformed and out-of-range ports too.
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be a valid origin.") from None
    if (parsed.scheme not in ({"https"} if https_only else {"http", "https"})
            or not parsed.hostname or not split_domain_port(parsed.netloc.lower())[0]
            or "*" in parsed.netloc or parsed.username is not None
            or parsed.password is not None or parsed.path or parsed.query or parsed.fragment):
        raise ImproperlyConfigured(f"{name} must be an explicit trusted origin (HTTPS in production).")
    return value


SECRET_KEY = required("DJANGO_SECRET_KEY")
DEBUG = boolean("DJANGO_DEBUG")
if not DEBUG and (len(SECRET_KEY) < 50 or len(set(SECRET_KEY)) < 5 or SECRET_KEY.startswith("django-insecure-")):
    raise ImproperlyConfigured("Use a long, randomly generated production DJANGO_SECRET_KEY.")
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if host.strip()]
if not DEBUG and (not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS):
    raise ImproperlyConfigured("Set explicit DJANGO_ALLOWED_HOSTS with DEBUG=false.")
if not DEBUG:
    for host in ALLOWED_HOSTS:
        domain, port = split_domain_port(host.lower())
        if not domain or port:
            raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must contain hostnames without schemes, paths or ports.")
CSRF_TRUSTED_ORIGINS = [origin(value.strip(), "DJANGO_CSRF_TRUSTED_ORIGINS", https_only=not DEBUG)
                        for value in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if value.strip()]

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
if not DEBUG:
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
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
if not DEBUG:
    if not _explicit_database_env:
        raise ImproperlyConfigured("Supply production POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_HOST explicitly outside .env.")
    if os.environ.get("DATABASE_URL", "").strip():
        raise ImproperlyConfigured("DATABASE_URL is unsupported; use explicit POSTGRES component variables.")
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": required("POSTGRES_DB"), "USER": required("POSTGRES_USER"),
    "PASSWORD": required("POSTGRES_PASSWORD"), "HOST": required("POSTGRES_HOST"),
    "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    "OPTIONS": {"sslmode": os.environ.get("POSTGRES_SSLMODE", "prefer" if DEBUG else "verify-full"), "connect_timeout": 5},
}}
_sslmode = DATABASES["default"]["OPTIONS"]["sslmode"]
if _sslmode not in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}:
    raise ImproperlyConfigured("POSTGRES_SSLMODE is invalid.")
if not DEBUG:
    # libpq otherwise prefers GSS encryption over SSL, even with verify-full.
    DATABASES["default"]["OPTIONS"]["gssencmode"] = "disable"
if os.environ.get("POSTGRES_SSLROOTCERT", "").strip():
    _rootcert = os.environ["POSTGRES_SSLROOTCERT"].strip()
    if not DEBUG and _rootcert != "system" and not (
            PurePosixPath(_rootcert).is_absolute() or PureWindowsPath(_rootcert).is_absolute()):
        raise ImproperlyConfigured("Production POSTGRES_SSLROOTCERT must be an absolute CA bundle path or system.")
    DATABASES["default"]["OPTIONS"]["sslrootcert"] = _rootcert
if not DEBUG:
    from config.database import validate_production_database
    try:
        validate_production_database(DATABASES["default"])
    except ValueError as error:
        raise ImproperlyConfigured(str(error)) from None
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
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
                    else "whitenoise.storage.CompressedStaticFilesStorage"},
}
MEDIA_URL = os.environ.get("DJANGO_MEDIA_URL", "/media/")
MEDIA_ROOT = Path(os.environ.get("DJANGO_MEDIA_ROOT", str(BASE_DIR / "media")))
_media_backend = os.environ.get("DJANGO_MEDIA_STORAGE_BACKEND", "").strip()
CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME", "").strip()
CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY", "").strip()
CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET", "")
if _media_backend == "accounts.cloudinary_storage.AuthenticatedProfileStorage":
    from accounts.cloudinary_storage import validate_configuration as validate_cloudinary
    validate_cloudinary(CLOUDINARY_CLOUD_NAME, CLOUDINARY_API_KEY, CLOUDINARY_API_SECRET)
if _media_backend:
    if not all(part.isidentifier() for part in _media_backend.split(".")) or "." not in _media_backend:
        raise ImproperlyConfigured("DJANGO_MEDIA_STORAGE_BACKEND must be a dotted storage class path.")
    STORAGES["default"]["BACKEND"] = _media_backend
if not DEBUG:
    if "DJANGO_MEDIA_URL" in os.environ:
        try:
            _media_url = urlsplit(MEDIA_URL)
            _media_url.port
            origin(f"{_media_url.scheme}://{_media_url.netloc}", "DJANGO_MEDIA_URL", https_only=True)
        except ValueError:
            raise ImproperlyConfigured("DJANGO_MEDIA_URL must be a separate HTTPS media location.") from None
        if (_media_url.scheme != "https" or not _media_url.hostname or _media_url.username
                or _media_url.password or _media_url.query or _media_url.fragment):
            raise ImproperlyConfigured("DJANGO_MEDIA_URL must be a separate HTTPS media location.")
    if "DJANGO_MEDIA_ROOT" in os.environ and not MEDIA_ROOT.is_absolute():
        raise ImproperlyConfigured("Production DJANGO_MEDIA_ROOT must be an absolute mount path.")
    if MEDIA_ROOT.resolve() == STATIC_ROOT.resolve() or STATIC_ROOT.resolve() in MEDIA_ROOT.resolve().parents or MEDIA_ROOT.resolve() in STATIC_ROOT.resolve().parents:
        raise ImproperlyConfigured("Static and media roots must not overlap.")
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
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
if EMAIL_BACKEND == "core.brevo.EmailBackend":
    from core.brevo import validate_configuration
    try:
        validate_configuration(BREVO_API_KEY, EMAIL_TIMEOUT, DEFAULT_FROM_EMAIL)
    except ValueError as error:
        raise ImproperlyConfigured(str(error)) from None
PASSWORD_RESET_TIMEOUT = 3600
PUBLIC_BASE_URL = origin(os.environ.get("DJANGO_PUBLIC_URL", "http://127.0.0.1:8001"),
                         "DJANGO_PUBLIC_URL", https_only=not DEBUG)
if not DEBUG and "DJANGO_MEDIA_URL" in os.environ and urlsplit(MEDIA_URL).hostname == urlsplit(PUBLIC_BASE_URL).hostname:
    raise ImproperlyConfigured("Production media delivery must use a separate hostname.")

# Production requires HTTPS; the development server is not a production server.
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
# Render probes the process over HTTP. Only this static liveness response is exempt.
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_HSTS_SECONDS = integer("DJANGO_HSTS_SECONDS", 0 if DEBUG else 31536000, 0, 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = boolean("DJANGO_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = boolean("DJANGO_HSTS_PRELOAD")
# Enable only after a reviewed proxy strips forged headers and direct backend
# access is restricted. This flag does not trust forwarded client IP addresses.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if boolean("DJANGO_TRUST_PROXY_SSL_HEADER") else None

# Explicit operator assertion that the Render Free edge is the only public ingress.
RENDER_FREE_EDGE_HTTPS = boolean("DJANGO_RENDER_FREE_EDGE_HTTPS")
if RENDER_FREE_EDGE_HTTPS:
    if DEBUG or os.environ.get("RENDER") != "true" or os.environ.get("RENDER_SERVICE_TYPE") != "web":
        raise ImproperlyConfigured("Render Free edge HTTPS requires a production Render web service.")
    if SECURE_PROXY_SSL_HEADER is not None:
        raise ImproperlyConfigured("Render Free edge HTTPS and forwarded HTTPS header trust are mutually exclusive.")

# Independent of HTTPS scheme trust; enable only after verifying the proxy chain.
from accounts.client_ip import proxy_networks
TRUST_PROXY_CLIENT_IP = boolean("DJANGO_TRUST_PROXY_CLIENT_IP")
_proxy_cidrs = os.environ.get("DJANGO_TRUSTED_PROXY_CIDRS", "")
TRUSTED_PROXY_CIDRS = tuple(value.strip() for value in _proxy_cidrs.split(",")) if _proxy_cidrs.strip() else ()
proxy_networks(TRUSTED_PROXY_CIDRS)
if TRUST_PROXY_CLIENT_IP and not TRUSTED_PROXY_CIDRS:
    raise ImproperlyConfigured("Client-IP forwarding requires explicit trusted proxy CIDRs.")
