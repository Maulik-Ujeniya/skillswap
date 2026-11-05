"""Offline production configuration inspection. Never probe provider services."""
from email.utils import parseaddr
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks.security.base import check_secret_key
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.http.request import split_domain_port, validate_host
from django.urls import reverse

from config.settings import origin
from config.database import validate_production_database


class Command(BaseCommand):
    help = "Inspect production readiness offline; never writes records or contacts providers."
    requires_system_checks = []
    requires_migrations_checks = False

    def handle(self, *args, **options):
        findings = []

        def report(level, code, message):
            findings.append((level, code, message))

        def require(condition, code, message):
            if not condition:
                report("ERROR", code, message)

        require(not settings.DEBUG, "debug", "Set DEBUG=False for production.")
        try:
            secret_ok = bool(settings.SECRET_KEY) and not check_secret_key(None)
        except ImproperlyConfigured:
            secret_ok = False
        require(secret_ok, "secret", "Configure a strong explicit DJANGO_SECRET_KEY.")
        hosts = settings.ALLOWED_HOSTS
        require(bool(hosts) and all(isinstance(h, str) and "*" not in h and
                split_domain_port(h.lower())[0] and not split_domain_port(h.lower())[1]
                for h in hosts), "hosts", "Configure explicit valid production ALLOWED_HOSTS.")
        for name in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
            require(getattr(settings, name, False), "https", "Enable HTTPS redirects and secure session/CSRF cookies.")
        require(settings.SESSION_COOKIE_HTTPONLY and settings.SECURE_CONTENT_TYPE_NOSNIFF and settings.X_FRAME_OPTIONS == "DENY",
                "headers", "Preserve session HttpOnly, content-type protection and frame denial.")
        public = None
        try:
            public = origin(settings.PUBLIC_BASE_URL, "DJANGO_PUBLIC_URL", https_only=True)
            for value in settings.CSRF_TRUSTED_ORIGINS:
                origin(value, "DJANGO_CSRF_TRUSTED_ORIGINS", https_only=True)
        except (ImproperlyConfigured, AttributeError, ValueError):
            report("ERROR", "origins", "Configure valid HTTPS public and CSRF origins.")
        if public:
            require(validate_host(urlsplit(public).hostname, hosts), "public-host", "Public origin must be covered by ALLOWED_HOSTS.")
        db = settings.DATABASES.get("default", {})
        try:
            validate_production_database(db)
        except ValueError:
            report("ERROR", "database-config", "Production PostgreSQL configuration is missing, local or invalid; inspect component inputs without logging values.")
        require(db.get("ENGINE") == "django.db.backends.postgresql" and
                all(db.get(key) for key in ("NAME", "USER", "PASSWORD", "HOST")),
                "database", "Configure explicit PostgreSQL connection settings.")
        tcp = str(db.get("HOST", "")).split(",")
        require(all(h.strip() and not h.strip().startswith(("/", "\\", "@")) and
                    not PureWindowsPath(h.strip()).drive for h in tcp),
                "database-host", "Production database endpoints must use explicit TCP hosts.")
        db_options = db.get("OPTIONS", {})
        require(db_options.get("sslmode") == "verify-full" and db_options.get("gssencmode") == "disable",
                "database-tls", "Require certificate-verified TLS without GSS taking precedence.")
        ca = db_options.get("sslrootcert")
        require(not ca or ca == "system" or PurePosixPath(ca).is_absolute() or PureWindowsPath(ca).is_absolute(),
                "database-ca", "Use an absolute CA bundle path or system trust.")
        report("EXTERNAL", "database", "Verify endpoint identity, CA trust and least-privilege access; no database connection attempted.")
        proxy = settings.SECURE_PROXY_SSL_HEADER
        require(proxy in (None, ("HTTP_X_FORWARDED_PROTO", "https")), "proxy", "Use only the reviewed forwarded-HTTPS configuration.")
        if proxy:
            report("WARNING", "proxy", "Forwarded HTTPS trust is enabled; configuration alone does not prove a safe proxy boundary.")
        if settings.RENDER_FREE_EDGE_HTTPS:
            report("EXTERNAL", "render-edge", "Confirm the service stays on Render Free and receives public traffic only through the HTTPS edge.")
        from accounts.client_ip import proxy_networks
        try:
            networks = proxy_networks(settings.TRUSTED_PROXY_CIDRS)
            require(not settings.TRUST_PROXY_CLIENT_IP or bool(networks), "client-ip", "Client-IP trust requires explicit proxy CIDRs.")
        except ImproperlyConfigured:
            report("ERROR", "client-ip", "Trusted proxy CIDRs are invalid.")
        if settings.TRUST_PROXY_CLIENT_IP:
            report("WARNING", "client-ip", "Forwarded client-IP trust is enabled; verify exclusive proxy ranges and append/overwrite behavior externally.")
        report("EXTERNAL", "proxy", "Verify backend restrictions and client-IP attribution for shared login throttles, including header stripping for any enabled header trust.")
        if not settings.SECURE_HSTS_SECONDS or not settings.SECURE_HSTS_INCLUDE_SUBDOMAINS or not settings.SECURE_HSTS_PRELOAD:
            report("WARNING", "hsts", "Review HSTS rollout and domain coverage; do not enable subdomains/preload automatically.")

        stores = settings.STORAGES
        if stores.get("default", {}).get("BACKEND") == "accounts.cloudinary_storage.AuthenticatedProfileStorage":
            from accounts.cloudinary_storage import validate_configuration
            try:
                validate_configuration(settings.CLOUDINARY_CLOUD_NAME, settings.CLOUDINARY_API_KEY, settings.CLOUDINARY_API_SECRET)
            except ImproperlyConfigured:
                report("ERROR", "media-credentials", "Configure private Cloudinary credentials for authenticated profile storage.")
        require(stores.get("default", {}).get("BACKEND") != "django.core.files.storage.FileSystemStorage",
                "media", "Local upload persistence is unestablished; configure reviewed persistent storage before launch.")
        try:
            media = urlsplit(settings.MEDIA_URL)
            media.port  # Validate malformed/out-of-range ports without printing the URL.
            require(media.scheme == "https" and bool(media.hostname) and not media.username and not media.password
                    and not media.query and not media.fragment and
                    (not public or media.hostname != urlsplit(public).hostname),
                    "media-origin", "Configure a separate HTTPS media origin.")
            static_root = Path(settings.STATIC_ROOT).resolve() if settings.STATIC_ROOT else None
            media_root = Path(settings.MEDIA_ROOT).resolve() if settings.MEDIA_ROOT else None
            require(not static_root or not media_root or not (
                static_root == media_root or static_root in media_root.parents or media_root in static_root.parents),
                "storage-paths", "Static and upload roots must not overlap.")
            require(static_root and (static_root / "vendor/bootstrap-5.3.3/bootstrap.min.css").is_file()
                    and (static_root / "css/main.css").is_file(),
                    "static", "Collect project static assets into STATIC_ROOT before launch.")
        except (OSError, ValueError, TypeError):
            report("ERROR", "storage", "Storage paths or media origin are invalid or unavailable.")
        require("whitenoise.middleware.WhiteNoiseMiddleware" in settings.MIDDLEWARE and
                stores.get("staticfiles", {}).get("BACKEND") == "whitenoise.storage.CompressedStaticFilesStorage",
                "static-serving", "Configure the existing production WhiteNoise middleware and storage.")
        report("EXTERNAL", "media", "Prove durability across restart/redeploy, scoped access, HTTPS delivery and backup restoration.")
        require(bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET),
                "oauth", "Configure Google OAuth credentials for the approved production application.")
        report("EXTERNAL", "oauth", "Register and test the HTTPS public origin plus " + reverse("google_callback") + "; no OAuth request attempted.")
        try:
            sender = parseaddr(settings.DEFAULT_FROM_EMAIL)[1]
            validate_email(sender)
            sender_ok = not sender.rsplit("@", 1)[-1].endswith(".invalid")
        except (ValidationError, ValueError, TypeError):
            sender_ok = False
        smtp_ok = (settings.EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend" and
                bool(settings.EMAIL_HOST and settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD) and
                (settings.EMAIL_USE_TLS or settings.EMAIL_USE_SSL) and sender_ok)
        brevo_ok = False
        if settings.EMAIL_BACKEND == "core.brevo.EmailBackend":
            from core.brevo import validate_configuration
            try:
                validate_configuration(getattr(settings, "BREVO_API_KEY", ""), settings.EMAIL_TIMEOUT, settings.DEFAULT_FROM_EMAIL)
                brevo_ok = sender_ok
            except ValueError:
                pass
        require(smtp_ok or brevo_ok, "email", "Configure an encrypted supported email transport and authorized sender.")
        report("EXTERNAL", "email", "Verify sender authorization, quotas and delivery; no email sent.")
        report("EXTERNAL", "operations", "Verify Linux startup, health checks, protected logs, backup recovery and owner launch approval.")
        for level, code, message in findings:
            self.stdout.write(f"{level} [{code}]: {message}")
        errors = sum(level == "ERROR" for level, _, _ in findings)
        self.stdout.write(f"Summary: {errors} blocking errors; "
                          f"{sum(l == 'WARNING' for l, _, _ in findings)} warnings; "
                          f"{sum(l == 'EXTERNAL' for l, _, _ in findings)} external verification requirements.")
        if errors:
            raise CommandError("Production configuration is incomplete. No external services were verified.")
        self.stdout.write("Local configuration checks passed. External verification remains mandatory; deployment is not approved.")
