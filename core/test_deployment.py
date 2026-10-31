"""Production configuration using synthetic values and disposable static files."""
import gzip
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.http import HttpResponse
from django.middleware.security import SecurityMiddleware
from django.test import Client, RequestFactory, SimpleTestCase, override_settings


class ProductionSettingsTests(SimpleTestCase):
    def load(self, **extra):
        env = {
            "DJANGO_SECRET_KEY": "fixture-only-production-key-0123456789-abcdefghijklmnopqrstuvwxyz",
            "DJANGO_ALLOWED_HOSTS": "production.example.invalid",
            "DJANGO_PUBLIC_URL": "https://production.example.invalid",
            "POSTGRES_DB": "fixture_never_connect", "POSTGRES_USER": "fixture",
            "POSTGRES_PASSWORD": "fixture-only", "POSTGRES_HOST": "db.example.invalid",
            **extra,
        }
        with patch.dict(os.environ, {k: v for k, v in env.items() if v is not None}, clear=True), patch("dotenv.load_dotenv"):
            return runpy.run_path(str(settings.BASE_DIR / "config/settings.py"))

    def test_production_default_and_security_flags(self):
        values = self.load()
        self.assertFalse(values["DEBUG"])
        for key in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_SSL_REDIRECT"):
            self.assertTrue(values[key])
        self.assertEqual(values["SECURE_HSTS_SECONDS"], 31536000)
        self.assertFalse(values["SECURE_HSTS_PRELOAD"])
        self.assertFalse(values["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
        self.assertIsNone(values["SECURE_PROXY_SSL_HEADER"])
        self.assertEqual(values["CSRF_TRUSTED_ORIGINS"], [])

    def test_missing_production_settings_fail(self):
        for key in ("DJANGO_SECRET_KEY", "DJANGO_ALLOWED_HOSTS", "DJANGO_PUBLIC_URL",
                    "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_HOST"):
            with self.subTest(key=key), self.assertRaises(ImproperlyConfigured):
                self.load(**{key: None})

    def test_invalid_secret_and_host_values_fail(self):
        cases = [{"DJANGO_SECRET_KEY": v} for v in ("short", "a" * 70, "<placeholder>", "django-insecure-" + "abc123" * 10)]
        cases += [{"DJANGO_ALLOWED_HOSTS": v} for v in ("", "*", "*.example.invalid", "https://example.invalid", "example.invalid/path", "example.invalid:443")]
        for extra in cases:
            with self.subTest(extra=extra), self.assertRaises(ImproperlyConfigured):
                self.load(**extra)

    def test_production_origins_are_explicit_https(self):
        for name in ("DJANGO_PUBLIC_URL", "DJANGO_CSRF_TRUSTED_ORIGINS"):
            for value in ("http://example.invalid", "https://*.example.invalid", "https://user:pass@example.invalid",
                          "https://example.invalid/path", "https://example.invalid?q=1", "https://example.invalid:bad", "https://bad host.invalid"):
                with self.subTest(name=name, value=value), self.assertRaises(ImproperlyConfigured):
                    self.load(**{name: value})
        self.assertEqual(len(self.load(DJANGO_CSRF_TRUSTED_ORIGINS="https://one.example.invalid,https://two.example.invalid:8443")["CSRF_TRUSTED_ORIGINS"]), 2)

    def test_postgresql_tls_defaults_and_validation(self):
        self.assertEqual(self.load()["DATABASES"]["default"]["OPTIONS"]["sslmode"], "verify-full")
        for value in ("disable", "allow", "prefer", "require", "verify-ca", "invalid"):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                self.load(POSTGRES_SSLMODE=value)
        self.assertEqual(self.load(POSTGRES_SSLROOTCERT="/fixture/provider-ca.pem")["DATABASES"]["default"]["OPTIONS"]["sslrootcert"], "/fixture/provider-ca.pem")

    def test_proxy_trust_requires_explicit_opt_in(self):
        self.assertIsNone(self.load(HTTP_X_FORWARDED_PROTO="https")["SECURE_PROXY_SSL_HEADER"])
        self.assertEqual(self.load(DJANGO_TRUST_PROXY_SSL_HEADER="true")["SECURE_PROXY_SSL_HEADER"], ("HTTP_X_FORWARDED_PROTO", "https"))
        with self.assertRaises(ImproperlyConfigured):
            self.load(DJANGO_TRUST_PROXY_SSL_HEADER="yes")

    def test_hsts_rollout_validation(self):
        self.assertEqual(self.load(DJANGO_HSTS_SECONDS="300")["SECURE_HSTS_SECONDS"], 300)
        self.assertTrue(self.load(DJANGO_HSTS_INCLUDE_SUBDOMAINS="true")["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
        for value in ("-1", "bad", "31536001"):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                self.load(DJANGO_HSTS_SECONDS=value)

    def test_development_behavior_and_upload_paths_unchanged(self):
        values = self.load(DJANGO_DEBUG="true", DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1", DJANGO_PUBLIC_URL=None)
        self.assertEqual(values["PUBLIC_BASE_URL"], "http://127.0.0.1:8001")
        self.assertEqual(values["DATABASES"]["default"]["OPTIONS"]["sslmode"], "prefer")
        self.assertEqual(values["SECURE_HSTS_SECONDS"], 0)
        self.assertFalse(values["SECURE_SSL_REDIRECT"])
        self.assertNotIn("whitenoise.middleware.WhiteNoiseMiddleware", values["MIDDLEWARE"])
        self.assertEqual(values["STORAGES"]["staticfiles"]["BACKEND"], "django.contrib.staticfiles.storage.StaticFilesStorage")
        self.assertEqual(values["MEDIA_ROOT"], settings.BASE_DIR / "media")
        self.assertEqual(values["STATIC_ROOT"], settings.BASE_DIR / "staticfiles")

    def test_production_static_storage_does_not_replace_upload_storage(self):
        values = self.load()
        self.assertEqual(values["MIDDLEWARE"][1], "whitenoise.middleware.WhiteNoiseMiddleware")
        self.assertEqual(values["STORAGES"]["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedStaticFilesStorage")
        self.assertEqual(values["STORAGES"]["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")

    def test_https_headers_and_explicit_proxy_support(self):
        values = self.load()
        names = ("DEBUG", "ALLOWED_HOSTS", "SECURE_SSL_REDIRECT", "SECURE_HSTS_SECONDS", "SECURE_PROXY_SSL_HEADER")
        with override_settings(**{k: values[k] for k in names}):
            middleware = SecurityMiddleware(lambda r: HttpResponse("fixture"))
            request = RequestFactory().get("/login/", HTTP_HOST="production.example.invalid", HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(middleware(request).status_code, 301)
            with override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
                response = middleware(request)
                self.assertEqual(response.status_code, 200)
                self.assertIn("max-age=31536000", response["Strict-Transport-Security"])

    def test_secure_login_form_and_csrf_rejection(self):
        values = self.load()
        names = ("DEBUG", "ALLOWED_HOSTS", "MIDDLEWARE", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_SSL_REDIRECT", "SECURE_HSTS_SECONDS", "SECURE_PROXY_SSL_HEADER", "STORAGES")
        with TemporaryDirectory(prefix="skillswap-static-") as root, override_settings(
                **{k: values[k] for k in names}, STATIC_ROOT=root):
            client = Client(enforce_csrf_checks=True)
            response = client.get("/login/", secure=True, HTTP_HOST="production.example.invalid")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.cookies["csrftoken"]["secure"])
            self.assertEqual(response["X-Frame-Options"], "DENY")
            self.assertEqual(client.post("/login/", {}, secure=True, HTTP_HOST="production.example.invalid").status_code, 403)
            self.assertEqual(client.post("/login/", {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}, secure=True,
                HTTP_HOST="production.example.invalid", HTTP_ORIGIN="https://untrusted.example.invalid").status_code, 403)

    def test_collection_and_serving_preserve_original_assets(self):
        from whitenoise.middleware import WhiteNoiseMiddleware
        values = self.load()
        with TemporaryDirectory(prefix="skillswap-collect-") as root, override_settings(
                DEBUG=False, STATIC_ROOT=root, STORAGES=values["STORAGES"]):
            call_command("collectstatic", interactive=False, verbosity=0)
            name = "vendor/bootstrap-5.3.3/bootstrap.min.css"
            original = (settings.BASE_DIR / "static" / name).read_bytes()
            self.assertEqual((Path(root) / name).read_bytes(), original)
            self.assertEqual(gzip.decompress((Path(root) / (name + ".gz")).read_bytes()), original)
            middleware = WhiteNoiseMiddleware(lambda r: HttpResponse(status=404))
            response = middleware(RequestFactory().get("/static/" + name))
            try:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(b"".join(response.streaming_content), original)
            finally:
                response.close()
            self.assertEqual(middleware(RequestFactory().get("/media/fixture.png")).status_code, 404)

    def test_gunicorn_configuration_safe_defaults_and_logs(self):
        with patch.dict(os.environ, {}, clear=True):
            values = runpy.run_path(str(settings.BASE_DIR / "gunicorn.conf.py"))
        self.assertEqual(values["wsgi_app"], "config.wsgi:application")
        self.assertEqual(values["bind"], "127.0.0.1:8000")
        self.assertEqual(values["secure_scheme_headers"], {})
        self.assertEqual(values["forwarded_allow_ips"], "")
        for token in ("%(r)s", "%(U)s", "%(q)s", "referer", "authorization"):
            self.assertNotIn(token, values["access_log_format"])
