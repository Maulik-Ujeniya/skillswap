"""Offline candidate-stack contracts; no provider SDK or real service is used."""
from io import StringIO
import os
import subprocess
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase

import deploy
from . import test_deployment, test_production_preflight


class HostingIntegrationReadinessTests(SimpleTestCase):
    def environment(self, host="ep-synthetic.region.example.invalid"):
        return {
            "DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "synthetic-production-secret-" * 3,
            "DJANGO_ALLOWED_HOSTS": "app.example.invalid", "DJANGO_PUBLIC_URL": "https://app.example.invalid",
            "DJANGO_CSRF_TRUSTED_ORIGINS": "https://app.example.invalid",
            "POSTGRES_DB": "synthetic_staging", "POSTGRES_USER": "synthetic_role",
            "POSTGRES_PASSWORD": "synthetic-private", "POSTGRES_HOST": host,
            "POSTGRES_SSLMODE": "verify-full", "POSTGRES_SSLROOTCERT": "system",
            "DJANGO_MEDIA_STORAGE_BACKEND": "future_cloudinary_adapter.PrivateStorage",
            "DJANGO_MEDIA_URL": "https://media.example.invalid/",
            "EMAIL_BACKEND": "core.brevo.EmailBackend", "BREVO_API_KEY": "synthetic-api-key",
            "DEFAULT_FROM_EMAIL": "SkillSwap <sender@example.org>",
            "GOOGLE_OAUTH_CLIENT_ID": "synthetic-client", "GOOGLE_OAUTH_CLIENT_SECRET": "synthetic-oauth",
        }

    def test_direct_and_pooled_candidate_shapes_preserve_tls_without_any_provider_io(self):
        for host in ("ep-synthetic.region.example.invalid", "ep-synthetic-pooler.region.example.invalid"):
            env = self.environment(host)
            with patch.dict(os.environ, env, clear=True), patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")), \
                    patch("psycopg.connect", side_effect=AssertionError("Database connection forbidden")), \
                    patch("core.brevo.build_opener", side_effect=AssertionError("Mail transport forbidden")):
                deploy.render_environment_check()
                values = test_deployment.ProductionSettingsTests().load(**env)
            db = values["DATABASES"]["default"]
            self.assertEqual(db["HOST"], host)
            self.assertEqual(db["OPTIONS"]["sslmode"], "verify-full")
            self.assertEqual(db["OPTIONS"]["sslrootcert"], "system")
            self.assertEqual(db["OPTIONS"]["gssencmode"], "disable")
            self.assertEqual(values["EMAIL_BACKEND"], "core.brevo.EmailBackend")
            self.assertFalse(values["DEBUG"])
            self.assertTrue(values["SESSION_COOKIE_SECURE"])
            self.assertEqual(values["STORAGES"]["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedStaticFilesStorage")

    def test_candidate_adapter_string_is_not_misrepresented_as_verified_media(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        with fixture.production(EMAIL_BACKEND="core.brevo.EmailBackend", BREVO_API_KEY="synthetic-api-key",
                STORAGES={"default": {"BACKEND": "future_cloudinary_adapter.PrivateStorage"},
                          "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}}), \
                patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")), \
                patch("psycopg.connect", side_effect=AssertionError("Database connection forbidden")), \
                patch("core.brevo.build_opener", side_effect=AssertionError("Mail transport forbidden")):
            output = fixture.run_scan()
        self.assertIn("0 blocking errors", output)
        for code in ("database", "media", "email", "proxy", "operations"):
            self.assertIn(f"EXTERNAL [{code}]", output)
        self.assertIn("deployment is not approved", output)
        self.assertNotIn("synthetic-api-key", output)

    def test_render_cannot_start_candidate_stack_with_ephemeral_local_uploads(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        out = StringIO()
        def run_offline_scan(args, **kwargs):
            self.assertEqual(args[1:], ["manage.py", "production_preflight"])
            try:
                call_command("production_preflight", stdout=out, stderr=StringIO())
            except CommandError:
                raise subprocess.CalledProcessError(1, args) from None
        with patch.dict(os.environ, self.environment(), clear=True), \
                fixture.production(EMAIL_BACKEND="core.brevo.EmailBackend", BREVO_API_KEY="synthetic-api-key",
                    STORAGES={"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                              "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}}), \
                patch("deploy.subprocess.run", side_effect=run_offline_scan), patch("deploy.os.execv") as execute:
            with self.assertRaises(subprocess.CalledProcessError):
                deploy.render_start()
            execute.assert_not_called()
        self.assertIn("ERROR [media]", out.getvalue())
