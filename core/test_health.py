"""Liveness and HTTPS boundaries, with database access forbidden by SimpleTestCase."""
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse


@override_settings(
    DEBUG=False,
    ALLOWED_HOSTS=["testserver"],
    SESSION_COOKIE_SECURE=True,
    CSRF_COOKIE_SECURE=True,
    SECURE_SSL_REDIRECT=True,
    SECURE_PROXY_SSL_HEADER=None,
    SECURE_REDIRECT_EXEMPT=[r"^healthz$"],
)
class HealthTests(SimpleTestCase):
    def test_anonymous_http_liveness_is_plain_200_without_redirect_or_cookies(self):
        self.assertEqual(reverse("core:healthz"), "/healthz")
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok\n")
        self.assertEqual(response["Content-Type"], "text/plain")
        self.assertNotIn("Location", response)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(response.cookies)

    def test_https_liveness_is_also_200(self):
        response = self.client.get("/healthz", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"ok\n")

    def test_supplied_session_cookie_does_not_load_user_or_database(self):
        self.client.cookies[settings.SESSION_COOKIE_NAME] = "synthetic-session-key"
        with patch("accounts.middleware.can_access") as access:
            response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        access.assert_not_called()
        self.assertFalse(response.cookies)

    def test_non_get_methods_do_not_execute_liveness(self):
        for method in ("post", "put", "patch", "delete", "head", "options"):
            with self.subTest(method=method):
                response = getattr(self.client, method)("/healthz")
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response["Allow"], "GET")

    def test_health_post_retains_csrf_enforcement(self):
        response = Client(enforce_csrf_checks=True).post("/healthz")
        self.assertEqual(response.status_code, 403)

    def test_exemption_is_exact_and_other_http_requests_still_redirect(self):
        for path in ("/login/", "/admin/login/", "/profile/", "/healthz/", "/healthz-extra"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(response["Location"], "https://testserver" + path)

    def test_untrusted_forwarded_proto_cannot_bypass_https_redirect(self):
        for header in ("https", "https,http"):
            with self.subTest(header=header):
                response = self.client.get("/login/", HTTP_X_FORWARDED_PROTO=header)
                self.assertEqual(response.status_code, 301)

    def test_existing_explicit_proxy_opt_in_handles_https_without_redirect_loop(self):
        with override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https")):
            response = self.client.get("/login/", HTTP_X_FORWARDED_PROTO="https")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.cookies["csrftoken"]["secure"])
            response = self.client.get("/login/", HTTP_X_FORWARDED_PROTO="http")
            self.assertEqual(response.status_code, 301)

    def test_production_defaults_keep_redirects_secure_cookies_and_proxy_opt_out(self):
        from .test_deployment import ProductionSettingsTests

        values = ProductionSettingsTests().load()
        self.assertEqual(values["SECURE_REDIRECT_EXEMPT"], [r"^healthz$"])
        self.assertIsNone(values["SECURE_PROXY_SSL_HEADER"])
        for name in ("SECURE_SSL_REDIRECT", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
            self.assertTrue(values[name])
