"""Offline Render configuration tests; synthetic environment, no cloud or DB writes."""
import json
import os
import subprocess
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

import deploy
from . import test_deployment, test_production_preflight


class RenderConfigurationTests(SimpleTestCase):
    def environment(self):
        values = {name: "synthetic-only" for name in deploy.RENDER_REQUIRED_ENV}
        return {**values, "EMAIL_HOST": "smtp.example.invalid", "EMAIL_HOST_USER": "synthetic",
                "EMAIL_HOST_PASSWORD": "synthetic-only", "DJANGO_DEBUG": "false", "POSTGRES_SSLMODE": "verify-full",
                "POSTGRES_HOST": "db.example.invalid"}

    def test_spec_is_free_web_only_with_explicit_runtime_and_no_release_hooks(self):
        spec = json.loads((deploy.ROOT / "render.yaml").read_text())
        self.assertEqual(set(spec), {"services"})
        self.assertEqual(len(spec["services"]), 1)
        service = spec["services"][0]
        self.assertEqual((service["type"], service["runtime"], service["plan"]), ("web", "python", "free"))
        self.assertEqual(service["autoDeployTrigger"], "off")
        self.assertEqual(service["branch"], "main")
        self.assertEqual(service["buildCommand"], "python deploy.py build")
        self.assertEqual(service["startCommand"], "python deploy.py render-start")
        self.assertFalse({"disk", "preDeployCommand", "initialDeployHook", "repo", "databases"} & service.keys())
        env = {item["key"]: item for item in service["envVars"]}
        self.assertEqual(env["PYTHON_VERSION"]["value"], "3.12.16")
        self.assertEqual(env["DJANGO_DEBUG"]["value"], "false")
        self.assertEqual(env["POSTGRES_SSLMODE"]["value"], "verify-full")
        for name in deploy.RENDER_REQUIRED_ENV:
            if name not in {"DJANGO_DEBUG", "POSTGRES_SSLMODE"}:
                self.assertEqual(env[name], {"key": name, "sync": False})
        for name in ("DJANGO_TRUST_PROXY_SSL_HEADER", "DJANGO_TRUST_PROXY_CLIENT_IP"):
            self.assertEqual(env[name]["value"], "false")

    def test_missing_or_placeholder_explicit_configuration_fails_without_values(self):
        for name in deploy.RENDER_REQUIRED_ENV:
            for value in ("", "<placeholder>"):
                with self.subTest(name=name), patch.dict(os.environ, {**self.environment(), name: value}, clear=True):
                    with self.assertRaises(RuntimeError) as failure:
                        deploy.render_environment_check()
                    self.assertNotIn("synthetic-only", str(failure.exception))

    def test_development_or_insecure_tls_intent_cannot_launch(self):
        for changes in ({"DJANGO_DEBUG": "true"}, {"DJANGO_DEBUG": ""},
                        *({"POSTGRES_SSLMODE": mode} for mode in ("", "require", "prefer", "disable", "verify-ca"))):
            with patch.dict(os.environ, {**self.environment(), **changes}, clear=True), self.assertRaises(RuntimeError):
                deploy.render_environment_check()

    def test_local_database_targets_cannot_be_used_including_failover_lists(self):
        for host in ("localhost", "LOCALHOST.", "app.localhost", "db.local", "localhost.localdomain", "127.1", "2130706433", "127.0.0.1", "::1",
                     "::ffff:127.0.0.1", "192.168.1.2", "0.0.0.0", "db.example.invalid,localhost"):
            with self.subTest(host=host), patch.dict(os.environ, {**self.environment(), "POSTGRES_HOST": host}, clear=True):
                with self.assertRaises(RuntimeError) as failure:
                    deploy.render_environment_check()
                self.assertNotIn(host, str(failure.exception))
        with patch.dict(os.environ, self.environment(), clear=True):
            deploy.render_environment_check()

    @override_settings(DEBUG=False, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend")
    def test_free_smtp_ports_block_launch_before_preflight_or_exec(self):
        for port in (25, 465, 587):
            with override_settings(EMAIL_PORT=port), patch.dict(os.environ, self.environment(), clear=True), \
                    patch("deploy.subprocess.run") as run, patch("deploy.os.execv") as execute:
                with self.assertRaisesMessage(RuntimeError, "blocks the configured SMTP port"):
                    deploy.render_start()
                run.assert_not_called()
                execute.assert_not_called()

    @override_settings(DEBUG=False, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_PORT=2525)
    def test_failed_readiness_prevents_server_without_migration_or_fallback(self):
        with patch.dict(os.environ, self.environment(), clear=True), \
                patch("deploy.subprocess.run", side_effect=subprocess.CalledProcessError(1, "preflight")) as run, \
                patch("deploy.os.execv") as execute, self.assertRaises(subprocess.CalledProcessError):
            deploy.render_start()
        run.assert_called_once_with([deploy.sys.executable, "manage.py", "production_preflight"], cwd=deploy.ROOT, check=True)
        execute.assert_not_called()

    @override_settings(DEBUG=False, EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend", EMAIL_PORT=2525)
    def test_passed_offline_scan_reuses_secure_port_binding_without_migration(self):
        with patch.dict(os.environ, {**self.environment(), "PORT": "10000"}, clear=True), \
                patch("deploy.subprocess.run") as run, patch("deploy.os.chdir"), patch("deploy.os.execv") as execute:
            deploy.render_start()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(execute.call_args.args[1][-2:], ["--bind", "0.0.0.0:10000"])

    def test_render_readiness_retains_existing_media_email_and_security_errors(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        for change, code in (({"STORAGES": {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"}}}, "media"),
                             ({"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend"}, "email"),
                             ({"SESSION_COOKIE_SECURE": False}, "https")):
            with fixture.production(**change):
                self.assertIn(f"ERROR [{code}]", fixture.run_scan(blocked=True))

    def test_settings_still_reject_missing_secrets_and_weaker_tls(self):
        from django.core.exceptions import ImproperlyConfigured
        for change in ({"DJANGO_SECRET_KEY": None}, {"POSTGRES_PASSWORD": None}, {"POSTGRES_SSLMODE": "require"}):
            with self.assertRaises(ImproperlyConfigured):
                test_deployment.ProductionSettingsTests().load(**change)

    def test_local_storage_and_static_defaults_are_not_changed(self):
        values = test_deployment.ProductionSettingsTests().load(DJANGO_DEBUG="true")
        self.assertEqual(values["DATABASES"]["default"]["OPTIONS"]["sslmode"], "prefer")
        self.assertEqual(values["STORAGES"]["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")
        self.assertEqual(values["MEDIA_ROOT"], deploy.ROOT / "media")
        self.assertNotIn("whitenoise.middleware.WhiteNoiseMiddleware", values["MIDDLEWARE"])
