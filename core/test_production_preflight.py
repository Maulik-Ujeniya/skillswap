"""Offline preflight tests: no database access, network calls or live credentials."""
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, override_settings

from core import test_deployment


class ProductionPreflightTests(SimpleTestCase):
    @contextmanager
    def production(self, **extra):
        values = test_deployment.ProductionSettingsTests().load()
        names = ("DEBUG", "SECRET_KEY", "ALLOWED_HOSTS", "DATABASES", "STORAGES", "MIDDLEWARE",
                 "SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "PUBLIC_BASE_URL",
                 "CSRF_TRUSTED_ORIGINS", "SECURE_PROXY_SSL_HEADER", "SECURE_HSTS_SECONDS",
                 "SECURE_HSTS_INCLUDE_SUBDOMAINS", "SECURE_HSTS_PRELOAD")
        with TemporaryDirectory(prefix="skillswap-preflight-") as root:
            for name in ("vendor/bootstrap-5.3.3/bootstrap.min.css", "css/main.css"):
                asset = Path(root) / "static" / name
                asset.parent.mkdir(parents=True, exist_ok=True)
                asset.write_text("/* synthetic fixture */")
            configured = {name: values[name] for name in names}
            configured.update(STATIC_ROOT=Path(root) / "static", MEDIA_ROOT=Path(root) / "uploads",
                MEDIA_URL="https://media.example.invalid/", GOOGLE_OAUTH_CLIENT_ID="fixture-id",
                GOOGLE_OAUTH_CLIENT_SECRET="fixture-oauth-secret", EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
                EMAIL_HOST="smtp.example.invalid", EMAIL_HOST_USER="fixture-user", EMAIL_HOST_PASSWORD="fixture-smtp-secret",
                EMAIL_USE_TLS=True, DEFAULT_FROM_EMAIL="SkillSwap <sender@example.org>",
                STORAGES={"default": {"BACKEND": "fixture.unimported.PersistentStorage"},
                          "staticfiles": values["STORAGES"]["staticfiles"]})
            with override_settings(**{**configured, **extra}):
                yield

    def run_scan(self, *, blocked=False):
        out, err = StringIO(), StringIO()
        if blocked:
            with self.assertRaises(CommandError) as failure:
                call_command("production_preflight", stdout=out, stderr=err)
            self.assertEqual(failure.exception.returncode, 1)
        else:
            call_command("production_preflight", stdout=out, stderr=err)
        return out.getvalue() + err.getvalue()

    def test_valid_local_configuration_still_requires_external_verification(self):
        with self.production():
            output = self.run_scan()
        self.assertIn("0 blocking errors", output)
        for code in ("database", "proxy", "media", "oauth", "email", "operations"):
            self.assertIn(f"EXTERNAL [{code}]", output)
        self.assertIn("/auth/google/callback/", output)
        self.assertIn("deployment is not approved", output)

    def test_missing_and_insecure_secret_debug_and_hosts_are_blocked(self):
        for extra, code in (({"SECRET_KEY": ""}, "secret"), ({"SECRET_KEY": "short"}, "secret"),
                ({"DEBUG": True}, "debug"), ({"ALLOWED_HOSTS": []}, "hosts"),
                ({"ALLOWED_HOSTS": ["*"]}, "hosts"), ({"ALLOWED_HOSTS": ["https://bad.example"]}, "hosts")):
            with self.subTest(code=code, extra=extra), self.production(**extra):
                self.assertIn(f"ERROR [{code}]", self.run_scan(blocked=True))

    def test_https_origins_and_security_flags_are_checked(self):
        for extra, code in (({"SECURE_SSL_REDIRECT": False}, "https"),
                ({"SESSION_COOKIE_SECURE": False}, "https"), ({"CSRF_COOKIE_SECURE": False}, "https"),
                ({"PUBLIC_BASE_URL": "http://example.org"}, "origins"),
                ({"CSRF_TRUSTED_ORIGINS": ["https://*.example.org"]}, "origins"),
                ({"SESSION_COOKIE_HTTPONLY": False}, "headers")):
            with self.subTest(code=code, extra=extra), self.production(**extra):
                self.assertIn(f"ERROR [{code}]", self.run_scan(blocked=True))

    def test_database_tls_and_socket_settings_are_blocked(self):
        base = test_deployment.ProductionSettingsTests().load()["DATABASES"]["default"]
        for changed, code in (({"OPTIONS": {"sslmode": "require"}}, "database-tls"),
                ({"HOST": "/tmp"}, "database-host"), ({"PASSWORD": ""}, "database"),
                ({"OPTIONS": {"sslmode": "verify-full", "gssencmode": "disable", "sslrootcert": "relative.pem"}}, "database-ca")):
            with self.subTest(code=code), self.production(DATABASES={"default": {**base, **changed}}):
                self.assertIn(f"ERROR [{code}]", self.run_scan(blocked=True))

    def test_proxy_opt_in_is_not_reported_as_verified(self):
        with self.production(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
            output = self.run_scan()
        self.assertIn("WARNING [proxy]", output)
        self.assertIn("EXTERNAL [proxy]", output)
        with self.production(SECURE_PROXY_SSL_HEADER=("HTTP_USER_HEADER", "yes")):
            self.assertIn("ERROR [proxy]", self.run_scan(blocked=True))

    def test_client_ip_trust_requires_ranges_and_external_evidence(self):
        with self.production(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("10.0.0.0/8",)):
            self.assertIn("WARNING [client-ip]", self.run_scan())
        with self.production(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=()):
            self.assertIn("ERROR [client-ip]", self.run_scan(blocked=True))
        with self.production(TRUST_PROXY_CLIENT_IP=True, TRUSTED_PROXY_CIDRS=("0.0.0.0/0",)):
            self.assertIn("ERROR [client-ip]", self.run_scan(blocked=True))

    def test_local_media_and_absent_static_files_block_readiness(self):
        with self.production(STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}},
                MEDIA_URL="/media/", STATIC_ROOT=""):
            output = self.run_scan(blocked=True)
        for code in ("media", "media-origin", "static", "static-serving"):
            self.assertIn(f"ERROR [{code}]", output)

    def test_missing_oauth_and_non_network_email_are_blocked(self):
        with self.production(GOOGLE_OAUTH_CLIENT_ID="", GOOGLE_OAUTH_CLIENT_SECRET="",
                EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            output = self.run_scan(blocked=True)
        self.assertIn("ERROR [oauth]", output)
        self.assertIn("ERROR [email]", output)

    def test_output_is_redacted_and_has_no_network_or_database_side_effects(self):
        with self.production(), patch("socket.socket.connect", side_effect=AssertionError("Network forbidden")) as connect, \
                patch("django.db.backends.base.base.BaseDatabaseWrapper.ensure_connection", side_effect=AssertionError("Database forbidden")) as database, \
                patch("smtplib.SMTP", side_effect=AssertionError("Email forbidden")) as smtp:
            output = self.run_scan()
        connect.assert_not_called()
        database.assert_not_called()
        smtp.assert_not_called()
        for private in ("fixture-oauth-secret", "fixture-smtp-secret", "fixture-user", "fixture-only", "db.example.invalid"):
            self.assertNotIn(private, output)

    def test_blocked_output_does_not_echo_sensitive_values(self):
        marker = "private-canary-value"
        with self.production(SECRET_KEY=marker, PUBLIC_BASE_URL=f"https://user:{marker}@example.org",
                MEDIA_URL=f"https://user:{marker}@example.org/media/"):
            output = self.run_scan(blocked=True)
        self.assertNotIn(marker, output)
