"""Render launch boundaries with synthetic settings and no provider or database I/O."""
from io import StringIO
import os
import runpy
import subprocess
from contextlib import contextmanager
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase

import deploy
from . import test_hosting_integration_readiness, test_production_preflight


class StagingLaunchGateTests(SimpleTestCase):
    def environment(self):
        return {**test_hosting_integration_readiness.HostingIntegrationReadinessTests().environment(),
                "PORT": "10000"}

    @contextmanager
    def forbid_services(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden")), \
                patch("psycopg.connect", side_effect=AssertionError("Database connection forbidden")), \
                patch("core.brevo.build_opener", side_effect=AssertionError("Mail transport forbidden")):
            yield

    def test_cli_rejections_are_nonzero_actionable_and_redacted_before_startup(self):
        cases = (({"DJANGO_DEBUG": "true"}, "DEBUG"),
                 ({"DJANGO_SECRET_KEY": ""}, "DJANGO_SECRET_KEY"),
                 ({"POSTGRES_HOST": "localhost"}, "external"),
                 ({"POSTGRES_SSLMODE": "require"}, "certificate-verified"),
                 ({"BREVO_API_KEY": ""}, "BREVO_API_KEY"))
        for change, diagnostic in cases:
            with self.subTest(change=change):
                err = StringIO()
                with patch.dict(os.environ, {**self.environment(), **change}, clear=True), \
                        patch("sys.argv", ["deploy.py", "render-start"]), patch("sys.stderr", err), \
                        patch("deploy.subprocess.run") as run, patch("deploy.os.execv") as execute, \
                        self.forbid_services(), self.assertRaises(SystemExit) as failure:
                    runpy.run_path(str(deploy.ROOT / "deploy.py"), run_name="__main__")
                self.assertEqual(failure.exception.code, 1)
                self.assertIn(diagnostic, err.getvalue())
                for marker in ("synthetic-private", "synthetic-api-key", "synthetic-oauth",
                               "synthetic-production-secret", "Traceback"):
                    self.assertNotIn(marker, err.getvalue())
                run.assert_not_called()
                execute.assert_not_called()

    def run_preflight(self, args, **kwargs):
        # Any additional subprocess (including migrate/createdb) fails the test.
        self.assertEqual(args, [deploy.sys.executable, "manage.py", "production_preflight"])
        self.assertEqual(kwargs, {"cwd": deploy.ROOT, "check": True})
        try:
            call_command("production_preflight", stdout=self.output, stderr=StringIO())
        except CommandError:
            raise subprocess.CalledProcessError(1, args) from None

    def test_real_readiness_failure_stops_worker_for_local_media_or_unsupported_mail(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        cases = (({"STORAGES": {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                               "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"}}}, "media"),
                 ({"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend"}, "email"))
        for change, diagnostic in cases:
            with self.subTest(code=diagnostic):
                self.output = StringIO()
                with patch.dict(os.environ, self.environment(), clear=True), \
                        fixture.production(EMAIL_BACKEND="core.brevo.EmailBackend", BREVO_API_KEY="synthetic-api-key"), \
                        self.settings(**change), self.forbid_services(), \
                        patch("deploy.subprocess.run", side_effect=self.run_preflight) as run, \
                        patch("deploy.os.execv") as execute, self.assertRaises(subprocess.CalledProcessError):
                    deploy.render_start()
                self.assertEqual(run.call_count, 1)
                execute.assert_not_called()
                self.assertIn(f"ERROR [{diagnostic}]", self.output.getvalue())

    def test_brevo_offline_gate_only_scans_then_executes_worker_never_connects_or_migrates(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        self.output = StringIO()
        with patch.dict(os.environ, self.environment(), clear=True), \
                fixture.production(EMAIL_BACKEND="core.brevo.EmailBackend", BREVO_API_KEY="synthetic-api-key"), \
                self.forbid_services(), patch("deploy.subprocess.run", side_effect=self.run_preflight) as run, \
                patch("deploy.os.chdir"), patch("deploy.os.execv") as execute:
            deploy.render_start()
        self.assertEqual(run.call_count, 1)
        execute.assert_called_once_with(deploy.sys.executable, [deploy.sys.executable, "-m", "gunicorn",
            "--config", "gunicorn.conf.py", "--bind", "0.0.0.0:10000"])
        for code in ("database", "media", "email", "proxy", "operations"):
            self.assertIn(f"EXTERNAL [{code}]", self.output.getvalue())
        self.assertIn("deployment is not approved", self.output.getvalue())
