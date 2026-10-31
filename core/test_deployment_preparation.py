"""Disposable deployment command and untrusted-header regressions."""
import os
import subprocess
from unittest.mock import call, patch

from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

import deploy
from accounts.email_services import request_allowed
from accounts.models import EmailRateLimit


class DeploymentCommandTests(SimpleTestCase):
    @override_settings(DEBUG=True)
    def test_development_settings_cannot_start_deployment(self):
        with patch("deploy.os.execv") as execute, self.assertRaises(RuntimeError):
            deploy.start()
        execute.assert_not_called()

    @override_settings(DEBUG=False)
    def test_provider_port_and_existing_gunicorn_config_are_used(self):
        with patch.dict(os.environ, {"PORT": "10000", "GUNICORN_BIND": "127.0.0.1:9999"}), \
                patch("deploy.os.chdir") as chdir, patch("deploy.os.execv") as execute:
            deploy.start()
        chdir.assert_called_once_with(deploy.ROOT)
        execute.assert_called_once_with(deploy.sys.executable, [deploy.sys.executable,
            "-m", "gunicorn", "--config", "gunicorn.conf.py", "--bind", "0.0.0.0:10000"])

    @override_settings(DEBUG=False)
    def test_missing_or_malformed_port_cannot_launch_server(self):
        for port in ("", "0", "65536", "abc", "10000;echo", "１２３"):
            with self.subTest(port=port), patch.dict(os.environ, {"PORT": port}), \
                    patch("deploy.os.execv") as execute, self.assertRaises(RuntimeError):
                deploy.start()
            execute.assert_not_called()

    @patch.dict(os.environ, {"DJANGO_DEBUG": "false"})
    def test_build_is_ordered_and_never_runs_migrations(self):
        with patch("deploy.production_check") as check, patch("deploy.subprocess.run") as run:
            deploy.build()
        check.assert_called_once_with()
        run.assert_has_calls([
            call([deploy.sys.executable, "-m", "pip", "install", "-r", "requirements-tooling.txt"], cwd=deploy.ROOT, check=True),
            call([deploy.sys.executable, "-m", "pip", "install", "-r", "requirements.txt"], cwd=deploy.ROOT, check=True),
            call([deploy.sys.executable, "manage.py", "check", "--deploy"], cwd=deploy.ROOT, check=True),
            call([deploy.sys.executable, "manage.py", "collectstatic", "--noinput"], cwd=deploy.ROOT, check=True),
        ])
        self.assertEqual(run.call_count, 4)

    @patch.dict(os.environ, {"DJANGO_DEBUG": "false"})
    def test_failed_install_stops_build_before_collection(self):
        with patch("deploy.subprocess.run", side_effect=subprocess.CalledProcessError(1, "pip")) as run, \
                patch("deploy.production_check") as check, self.assertRaises(subprocess.CalledProcessError):
            deploy.build()
        self.assertEqual(run.call_count, 1)
        check.assert_not_called()

    def test_build_requires_explicit_production_intent_before_installing(self):
        with patch.dict(os.environ, {"DJANGO_DEBUG": "true"}), patch("deploy.subprocess.run") as run, self.assertRaises(RuntimeError):
            deploy.build()
        run.assert_not_called()


class UntrustedProxyTests(TestCase):
    def test_forged_headers_cannot_reset_shared_login_ip_budget(self):
        for path in ("/login/", "/admin/login/"):
            with self.subTest(path=path):
                EmailRateLimit.objects.all().delete()
                for index in range(3):
                    request = RequestFactory().post(path, REMOTE_ADDR="192.0.2.1",
                        HTTP_X_FORWARDED_FOR=f"198.51.100.{index}",
                        HTTP_X_REAL_IP=f"203.0.113.{index}", HTTP_FORWARDED=f"for=203.0.113.{index}")
                    self.assertEqual(request_allowed(request, "login", f"fixture-{index}", ip_limit=1), index == 0)
                self.assertEqual(EmailRateLimit.objects.count(), 2)

    def test_distinct_direct_clients_keep_separate_ip_budgets(self):
        for ip in ("192.0.2.1", "192.0.2.2"):
            request = RequestFactory().post("/login/", REMOTE_ADDR=ip)
            self.assertTrue(request_allowed(request, "login", "fixture", ip_limit=1))
