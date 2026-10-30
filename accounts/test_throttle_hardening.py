"""Isolated PostgreSQL regressions; no real users or network email."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier, Event
from unittest.mock import patch

from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.management import call_command, CommandError
from django.db import close_old_connections, transaction
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from .email_services import digest, permit, request_allowed
from .models import EmailRateLimit


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LoginIdentifierTests(TestCase):
    password = "Disposable-Login-984!"

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("fixture_owner", password=cls.password, is_staff=True)

    def post(self, url, identifier, ip="192.0.2.10", password=None):
        client = Client()
        response = client.post(url, {"username": identifier,
            "password": password or self.password}, REMOTE_ADDR=ip)
        return client, response

    def test_nfkc_equivalents_share_budget_across_endpoints_and_browsers(self):
        wide = "".join(chr(ord(c) + 0xFEE0) for c in self.user.username)
        for i in range(10):
            _, response = self.post("/login/" if i % 2 else "/admin/login/",
                self.user.username if i % 2 else wide, password="wrong")
            self.assertEqual(response.status_code, 200)
        for url in ("/login/", "/admin/login/"):
            for identifier in (self.user.username, wide, "  " + wide + "  "):
                client, response = self.post(url, identifier, ip="192.0.2.11")
                self.assertEqual(response.status_code, 200)
                self.assertNotIn(SESSION_KEY, client.session)
                self.assertEqual(response.context["form"].non_field_errors().as_data()[0].code, "invalid_login")
        self.assertEqual(EmailRateLimit.objects.get(key=digest(self.user.username, "login.email")).count, 10)

    def test_composed_decomposed_names_share_budget(self):
        user = get_user_model().objects.create_user("caf\u00e9", password=self.password, is_staff=True)
        request = RequestFactory().post("/login/", REMOTE_ADDR="192.0.2.10")
        for _ in range(10):
            self.assertTrue(request_allowed(request, "login", user.username, ip_limit=30, email_limit=10))
        for url in ("/login/", "/admin/login/"):
            client, response = self.post(url, "cafe\u0301")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(SESSION_KEY, client.session)

    def test_case_insensitive_email_and_whitespace_keep_one_budget(self):
        self.user.email = "fixture@example.invalid"
        self.user.save(update_fields=["email"])
        for _ in range(10):
            self.post("/login/", "  FIXTURE@example.invalid  ", password="wrong")
        client, response = self.post("/admin/login/", self.user.email)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, client.session)

    def test_normalized_identifier_can_login_before_limit(self):
        wide = "".join(chr(ord(c) + 0xFEE0) for c in self.user.username)
        for url in ("/login/", "/admin/login/"):
            client, response = self.post(url, wide)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(int(client.session[SESSION_KEY]), self.user.pk)

    def test_invalid_field_still_consumes_ip_budget_without_authentication(self):
        client, response = self.post("/login/", "x" * 300)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, client.session)
        self.assertEqual(EmailRateLimit.objects.count(), 1)


class ThrottleRetentionTests(TestCase):
    def test_exhausted_ip_does_not_create_or_touch_identifier_buckets(self):
        req = RequestFactory().post("/login/", REMOTE_ADDR="192.0.2.12")
        for _ in range(30):
            self.assertTrue(permit("login.ip", "192.0.2.12", 30))
        permit("login.email", "existing", 10)
        before = list(EmailRateLimit.objects.order_by("pk").values())
        for i in range(25):
            self.assertFalse(request_allowed(req, "login", f"new{i}", ip_limit=30, email_limit=10))
        self.assertFalse(request_allowed(req, "login", "existing", ip_limit=30, email_limit=10))
        self.assertEqual(before, list(EmailRateLimit.objects.order_by("pk").values()))

    def test_expiry_boundary_reopens_budget_without_cleanup(self):
        now = timezone.now()
        with patch("accounts.email_services.timezone.now", return_value=now):
            self.assertTrue(permit("fixture", "key", 1))
            self.assertFalse(permit("fixture", "key", 1))
        with patch("accounts.email_services.timezone.now", return_value=now + timedelta(hours=1, microseconds=-1)):
            self.assertFalse(permit("fixture", "key", 1))
        with patch("accounts.email_services.timezone.now", return_value=now + timedelta(hours=1)):
            self.assertTrue(permit("fixture", "key", 1))
        self.assertEqual(EmailRateLimit.objects.get().count, 1)

    def test_cleanup_is_bounded_and_keeps_active_and_recently_expired_rows(self):
        now = timezone.now()
        for i in range(3):
            EmailRateLimit.objects.create(key=f"stale{i}", window_start=now - timedelta(days=2), count=10)
        for key, age in (("active", timedelta(minutes=59)), ("recent", timedelta(hours=2))):
            EmailRateLimit.objects.create(key=key, window_start=now-age, count=10)
        call_command("cleanup_throttle_buckets", batch_size=2, stdout=StringIO())
        self.assertEqual(EmailRateLimit.objects.filter(key__startswith="stale").count(), 1)
        self.assertEqual(EmailRateLimit.objects.filter(key__in=["active", "recent"]).count(), 2)
        call_command("cleanup_throttle_buckets", stdout=StringIO())
        self.assertEqual(EmailRateLimit.objects.count(), 2)

    def test_cleanup_rejects_unbounded_batches_without_deleting(self):
        EmailRateLimit.objects.create(key="stale", window_start=timezone.now()-timedelta(days=2))
        for size in (0, -1, 10001):
            with self.assertRaises(CommandError):
                call_command("cleanup_throttle_buckets", batch_size=size, stdout=StringIO())
        self.assertEqual(EmailRateLimit.objects.count(), 1)


class ThrottleConcurrencyTests(TransactionTestCase):
    def test_concurrent_first_attempts_enforce_single_budget(self):
        barrier = Barrier(2)
        def attempt(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return permit("fixture", "same-key", 1)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), [False, True])
        self.assertEqual(EmailRateLimit.objects.get().count, 1)

    def test_cleanup_skips_locked_bucket_and_later_removes_it(self):
        stale = EmailRateLimit.objects.create(key="locked", window_start=timezone.now()-timedelta(days=2))
        locked, release = Event(), Event()
        def hold():
            close_old_connections()
            try:
                with transaction.atomic():
                    EmailRateLimit.objects.select_for_update().get(pk=stale.pk)
                    locked.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("Timed out releasing fixture lock")
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(hold)
            try:
                self.assertTrue(locked.wait(timeout=10))
                call_command("cleanup_throttle_buckets", stdout=StringIO())
                self.assertTrue(EmailRateLimit.objects.filter(pk=stale.pk).exists())
            finally:
                release.set()
            future.result(timeout=10)
        call_command("cleanup_throttle_buckets", stdout=StringIO())
        self.assertFalse(EmailRateLimit.objects.exists())
