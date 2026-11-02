"""Provider-neutral checks with synthetic settings and isolated user fixtures."""
import runpy

from django.conf import settings
from django.contrib.auth import get_user_model, SESSION_KEY
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import Resolver404, resolve

from core import test_deployment
from accounts.email_services import request_allowed


class PortableConfigurationTests(SimpleTestCase):
    def load(self, **extra):
        return test_deployment.ProductionSettingsTests().load(**extra)

    def test_production_requires_tcp_for_every_failover_host(self):
        for host in ("/var/run/postgresql", "@socket", "C:\\postgres", "db.example.invalid,",
                     "db.example.invalid,/tmp", "db.example.invalid,@socket"):
            with self.subTest(host=host), self.assertRaises(ImproperlyConfigured):
                self.load(POSTGRES_HOST=host)
        # Public literals are syntax fixtures only; no connection is attempted.
        # Reserved documentation ranges are now deliberately rejected in production.
        for host in ("db.example.invalid", "8.8.8.8", "2606:4700:4700::1111", "one.example.invalid,two.example.invalid"):
            with self.subTest(host=host):
                self.assertEqual(self.load(POSTGRES_HOST=host)["DATABASES"]["default"]["HOST"], host)

    def test_production_does_not_prefer_gss_over_verified_tls(self):
        options = self.load()["DATABASES"]["default"]["OPTIONS"]
        self.assertEqual(options["sslmode"], "verify-full")
        self.assertEqual(options["gssencmode"], "disable")

    def test_explicit_ca_configuration_is_unambiguous(self):
        for value in ("root.crt", "../root.crt", "<provider-ca>", "https://ca.example.invalid/root.crt"):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                self.load(POSTGRES_SSLROOTCERT=value)
        for value in ("/mounted/provider-ca.pem", "C:\\certificates\\provider.pem", "system"):
            with self.subTest(value=value):
                self.assertEqual(self.load(POSTGRES_SSLROOTCERT=value)["DATABASES"]["default"]["OPTIONS"]["sslrootcert"], value)
        # No synthetic CA is opened or service contacted. libpq validates real trust at connection time.
        self.assertNotIn("sslrootcert", self.load()["DATABASES"]["default"]["OPTIONS"])

    def test_development_connection_options_remain_unchanged(self):
        options = self.load(DJANGO_DEBUG="true", POSTGRES_HOST="/tmp", POSTGRES_SSLROOTCERT="local-ca.pem")["DATABASES"]["default"]["OPTIONS"]
        self.assertEqual(options, {"sslmode": "prefer", "connect_timeout": 5, "sslrootcert": "local-ca.pem"})

    @override_settings(SECURE_PROXY_SSL_HEADER=None)
    def test_forwarded_proto_is_not_trusted_by_default(self):
        request = RequestFactory().get("/login/", HTTP_X_FORWARDED_PROTO="https",
            HTTP_FORWARDED="proto=https;for=198.51.100.1")
        self.assertFalse(request.is_secure())
        self.assertIsNone(self.load()["SECURE_PROXY_SSL_HEADER"])

    @override_settings(DEBUG=False)
    def test_production_routes_do_not_serve_local_uploads(self):
        urls = runpy.run_path(str(settings.BASE_DIR / "config/urls.py"))["urlpatterns"]
        with self.assertRaises(Resolver404):
            resolve("/media/profile_pictures/fixture.png", urlconf=tuple(urls))
        values = self.load()
        self.assertEqual(values["MEDIA_ROOT"], settings.BASE_DIR / "media")
        self.assertEqual(values["STORAGES"]["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ForwardedLoginTests(TestCase):
    def test_both_login_endpoints_reject_spoofing_after_shared_ip_limit(self):
        user = get_user_model().objects.create_user("portable_fixture", password="Disposable-Password-926!", is_staff=True)
        request = RequestFactory().post("/login/", REMOTE_ADDR="192.0.2.99")
        for index in range(30):
            self.assertTrue(request_allowed(request, "login", f"fixture-{index}", ip_limit=30, email_limit=10))
        for path in ("/login/", "/admin/login/"):
            client = Client()
            response = client.post(path, {"username": user.username, "password": "Disposable-Password-926!"},
                REMOTE_ADDR="192.0.2.99", HTTP_X_FORWARDED_FOR="198.51.100.77",
                HTTP_X_REAL_IP="203.0.113.77", HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(SESSION_KEY, client.session)
            self.assertEqual(response.context["form"].non_field_errors().as_data()[0].code, "invalid_login")
