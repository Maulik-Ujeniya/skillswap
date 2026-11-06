"""Offline Render configuration tests; synthetic environment, no cloud or DB writes."""
import json
import os
import runpy
import subprocess
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, SimpleTestCase, override_settings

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
        self.assertEqual(service["healthCheckPath"], "/healthz")
        self.assertFalse({"disk", "preDeployCommand", "initialDeployHook", "repo", "databases"} & service.keys())
        env = {item["key"]: item for item in service["envVars"]}
        self.assertEqual(env["PYTHON_VERSION"]["value"], "3.12.16")
        self.assertEqual(env["DJANGO_DEBUG"]["value"], "false")
        self.assertEqual(env["POSTGRES_SSLMODE"]["value"], "verify-full")
        self.assertEqual(env["DJANGO_RENDER_FREE_EDGE_HTTPS"]["value"], "true")
        self.assertTrue(set(deploy.RENDER_ORIGIN_ENV).isdisjoint(env))
        for name in deploy.RENDER_REQUIRED_ENV:
            if name not in deploy.RENDER_ORIGIN_ENV:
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

    def render_origin_environment(self):
        return {
            "RENDER": "true", "RENDER_SERVICE_TYPE": "web", "DJANGO_DEBUG": "false",
            "RENDER_EXTERNAL_URL": "https://fixture-service.onrender.com/",
            "RENDER_EXTERNAL_HOSTNAME": "fixture-service.onrender.com",
        }

    def load_without_origins(self, **overrides):
        return test_deployment.ProductionSettingsTests().load(**{
            **dict.fromkeys(deploy.RENDER_ORIGIN_ENV), **self.render_origin_environment(), **overrides,
        })

    def load_parent_and_worker_settings(self, environment, dotenv_values):
        def load_dotenv(_path, *, override):
            self.assertFalse(override)
            for name, value in dotenv_values.items():
                os.environ.setdefault(name, value)

        fixture = {
            "DJANGO_SECRET_KEY": "offline-fixture-key-abcdefghijklmnopqrstuvwxyz-0123456789",
            "POSTGRES_DB": "fixture_never_connect", "POSTGRES_HOST": "db.example.invalid",
            "POSTGRES_USER": "fixture", "POSTGRES_PASSWORD": "fixture-only",
            **environment,
        }
        with patch.dict(os.environ, fixture, clear=True), patch("dotenv.load_dotenv", side_effect=load_dotenv):
            path = str(deploy.ROOT / "config" / "settings.py")
            parent = runpy.run_path(path)
            # Gunicorn loads settings afresh using the environment inherited from deploy.py.
            worker = runpy.run_path(path)
        names = ("PUBLIC_BASE_URL", "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS")
        return tuple(parent[name] for name in names), tuple(worker[name] for name in names)

    def test_render_parent_and_worker_agree_despite_conflicting_dotenv(self):
        host = "fixture-service.onrender.com"
        origin = f"https://{host}"
        dotenv_values = {"DJANGO_PUBLIC_URL": "https://copied.example.org", "DJANGO_ALLOWED_HOSTS": "copied.example.org",
                         "DJANGO_CSRF_TRUSTED_ORIGINS": "https://copied.example.org"}
        for overrides, expected in (
            ({}, (origin, [host], [origin])),
            ({"DJANGO_ALLOWED_HOSTS": f"{host},extra.example.org",
              "DJANGO_CSRF_TRUSTED_ORIGINS": "https://extra.example.org"},
             (origin, [host, "extra.example.org"], ["https://extra.example.org"])),
        ):
            with self.subTest(overrides=overrides):
                parent, worker = self.load_parent_and_worker_settings(
                    {**self.render_origin_environment(), **overrides}, dotenv_values,
                )
                self.assertEqual(parent, expected)
                self.assertEqual(worker, expected)

    def test_local_dotenv_still_fills_unset_origins_without_overwriting_environment(self):
        environment = {**self.render_origin_environment(), "DJANGO_DEBUG": "true", "DJANGO_ALLOWED_HOSTS": "localhost"}
        dotenv_values = {"DJANGO_PUBLIC_URL": "http://127.0.0.1:9000", "DJANGO_ALLOWED_HOSTS": "127.0.0.1",
                         "DJANGO_CSRF_TRUSTED_ORIGINS": "http://127.0.0.1:9000"}
        parent, worker = self.load_parent_and_worker_settings(environment, dotenv_values)
        expected = ("http://127.0.0.1:9000", ["localhost"], ["http://127.0.0.1:9000"])
        self.assertEqual(parent, expected)
        self.assertEqual(worker, expected)

    def test_render_metadata_supplies_origins_for_settings_startup_and_preflight(self):
        values = self.load_without_origins()
        self.assertEqual(values["PUBLIC_BASE_URL"], "https://fixture-service.onrender.com")
        self.assertEqual(values["ALLOWED_HOSTS"], ["fixture-service.onrender.com"])
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], ["https://fixture-service.onrender.com"])

        env = {name: value for name, value in self.environment().items() if name not in deploy.RENDER_ORIGIN_ENV}
        with patch.dict(os.environ, {**env, **self.render_origin_environment()}, clear=True):
            deploy.render_environment_check()

        fixture = test_production_preflight.ProductionPreflightTests()
        with fixture.production(**{name: values[name] for name in ("PUBLIC_BASE_URL", "ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS")}):
            self.assertIn("0 blocking errors", fixture.run_scan())

    def test_explicit_origins_override_render_defaults(self):
        values = self.load_without_origins(DJANGO_PUBLIC_URL="https://custom.example.org",
                                           DJANGO_ALLOWED_HOSTS="custom.example.org")
        self.assertEqual(values["PUBLIC_BASE_URL"], "https://custom.example.org")
        self.assertEqual(values["ALLOWED_HOSTS"], ["custom.example.org"])
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], ["https://fixture-service.onrender.com"])

        values = self.load_without_origins(DJANGO_PUBLIC_URL="https://custom.example.org",
                                           DJANGO_ALLOWED_HOSTS="custom.example.org",
                                           DJANGO_CSRF_TRUSTED_ORIGINS="https://custom.example.org",
                                           RENDER_EXTERNAL_URL=None, RENDER_EXTERNAL_HOSTNAME=None)
        self.assertEqual(values["PUBLIC_BASE_URL"], "https://custom.example.org")
        self.assertEqual(values["ALLOWED_HOSTS"], ["custom.example.org"])
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], ["https://custom.example.org"])

        values = self.load_without_origins(DJANGO_PUBLIC_URL="https://custom.example.org")
        fixture = test_production_preflight.ProductionPreflightTests()
        with fixture.production(PUBLIC_BASE_URL=values["PUBLIC_BASE_URL"], ALLOWED_HOSTS=values["ALLOWED_HOSTS"]):
            self.assertIn("ERROR [public-host]", fixture.run_scan(blocked=True))

    def test_render_defaults_cannot_rescue_explicit_blank_or_placeholder(self):
        for name in deploy.RENDER_ORIGIN_ENV:
            for value in ("", " ", "<placeholder>"):
                env = {**self.environment(), **self.render_origin_environment(), name: value}
                env.pop(next(other for other in deploy.RENDER_ORIGIN_ENV if other != name))
                with self.subTest(name=name, value=value), \
                        patch.dict(os.environ, env, clear=True), \
                        self.assertRaisesMessage(RuntimeError, name):
                    deploy.render_environment_check()

    def test_render_metadata_must_be_a_matching_bare_https_origin_and_hostname(self):
        host = "fixture-service.onrender.com"
        for url in (None, f"http://{host}", "https://other.onrender.com", f"https://{host}:443",
                    f"https://user@{host}", f"https://{host}/path", f"https://{host}?x=1",
                    f"https://{host}#", f"https://{host}//", f"\nhttps://{host}"):
            with self.subTest(url=url), self.assertRaisesMessage(ImproperlyConfigured, "RENDER_EXTERNAL_URL"):
                self.load_without_origins(RENDER_EXTERNAL_URL=url)
        for hostname in (None, "*.onrender.com", "onrender.com", "-bad.onrender.com",
                         f"https://{host}", f"{host}:443", f"{host}.example.org", f"{host},other.onrender.com"):
            with self.subTest(hostname=hostname), self.assertRaisesMessage(ImproperlyConfigured, "RENDER_EXTERNAL_HOSTNAME"):
                self.load_without_origins(RENDER_EXTERNAL_HOSTNAME=hostname)

    def test_render_defaults_are_limited_to_production_web_services(self):
        for overrides in ({"RENDER": None}, {"RENDER_SERVICE_TYPE": "worker"}):
            with self.subTest(overrides=overrides), self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_ALLOWED_HOSTS"):
                self.load_without_origins(**overrides)
        values = self.load_without_origins(DJANGO_DEBUG="true")
        self.assertEqual(values["PUBLIC_BASE_URL"], "http://127.0.0.1:8001")
        self.assertEqual(values["ALLOWED_HOSTS"], [])
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], [])


class RenderEdgeHTTPSTests(SimpleTestCase):
    def test_edge_mode_requires_explicit_render_production_opt_in(self):
        load = test_deployment.ProductionSettingsTests().load
        render_web = {"RENDER": "true", "RENDER_SERVICE_TYPE": "web"}
        self.assertFalse(load(**render_web)["RENDER_FREE_EDGE_HTTPS"])

        enabled = {**render_web, "DJANGO_RENDER_FREE_EDGE_HTTPS": "true"}
        values = load(**enabled)
        self.assertTrue(values["RENDER_FREE_EDGE_HTTPS"])
        self.assertIsNone(values["SECURE_PROXY_SSL_HEADER"])
        for name in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
            self.assertTrue(values[name])

        for extra in ({"RENDER": None}, {"RENDER_SERVICE_TYPE": "pserv"}, {"DJANGO_DEBUG": "true"},
                      {"DJANGO_TRUST_PROXY_SSL_HEADER": "true"}):
            with self.subTest(extra=extra), self.assertRaises(ImproperlyConfigured):
                load(**{**enabled, **extra})

    def test_preflight_reports_free_edge_boundary_for_operator_verification(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        with fixture.production(RENDER_FREE_EDGE_HTTPS=True):
            self.assertIn("EXTERNAL [render-edge]", fixture.run_scan())

    @override_settings(ALLOWED_HOSTS=["testserver"], SECURE_SSL_REDIRECT=True, SECURE_PROXY_SSL_HEADER=None,
                       SECURE_REDIRECT_EXEMPT=[r"^healthz$"], SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
                       SECURE_HSTS_SECONDS=300, CSRF_TRUSTED_ORIGINS=[])
    def test_wsgi_uses_edge_scheme_without_trusting_headers_and_keeps_https_csrf_checks(self):
        factory = RequestFactory(HTTP_HOST="testserver")

        def load_wsgi(edge_enabled):
            with override_settings(RENDER_FREE_EDGE_HTTPS=edge_enabled):
                return runpy.run_path(str(deploy.ROOT / "config" / "wsgi.py"))["application"]

        def request(application, req):
            response = application(req.environ, lambda status, headers: None)
            self.addCleanup(response.close)
            return response

        direct = load_wsgi(False)
        self.assertEqual(request(direct, factory.get("/login/", HTTP_X_FORWARDED_PROTO="https")).status_code, 301)

        edge = load_wsgi(True)
        health = request(edge, factory.get("/healthz"))
        self.assertEqual((health.status_code, health.content), (200, b"ok\n"))
        self.assertNotIn("Strict-Transport-Security", health)

        for headers in ({}, {"HTTP_X_FORWARDED_PROTO": "http,https", "HTTP_FORWARDED": "proto=http"}):
            with self.subTest(headers=headers):
                login = request(edge, factory.get("/login/", **headers))
                self.assertEqual(login.status_code, 200)
                self.assertEqual(login["Strict-Transport-Security"], "max-age=300")
                self.assertTrue(login.cookies[settings.CSRF_COOKIE_NAME]["secure"])

        token = login.cookies[settings.CSRF_COOKIE_NAME].value
        # A valid CSRF request reaches the existing database-backed login throttle.
        with patch("accounts.email_services.request_allowed", return_value=True) as throttle:
            for headers, expected in (({}, 403), ({"HTTP_REFERER": "http://testserver/login/"}, 403),
                                      ({"HTTP_ORIGIN": "https://other.example.invalid"}, 403),
                                      ({"HTTP_ORIGIN": "https://testserver"}, 200),
                                      ({"HTTP_REFERER": "https://testserver/login/"}, 200)):
                with self.subTest(headers=headers):
                    response = request(edge, factory.post(
                        "/login/", {"csrfmiddlewaretoken": token},
                        HTTP_COOKIE=f"{settings.CSRF_COOKIE_NAME}={token}", **headers,
                    ))
                    self.assertEqual(response.status_code, expected)
        self.assertEqual(throttle.call_count, 2)
