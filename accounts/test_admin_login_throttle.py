"""Login security uses disposable PostgreSQL accounts and no live email."""
from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import ThrottledAdminAuthenticationForm
from .models import EmailRateLimit


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AdminLoginThrottleTests(TestCase):
    password = "Disposable-admin-fixture-835!"

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.staff = User.objects.create_user("throttle_staff", password=cls.password, is_staff=True)
        cls.member = User.objects.create_user("throttle_member", password=cls.password)
        cls.inactive = User.objects.create_user("throttle_inactive", password=cls.password,
                                                is_staff=True, is_active=False)

    def post(self, *, username=None, password=None, client=None, url=None, **meta):
        return (client or self.client).post(url or reverse("admin:login"), {
            "username": self.staff.username if username is None else username,
            "password": self.password if password is None else password,
            "next": reverse("admin:index"),
        }, **meta)

    def assert_blocked(self, response, client=None):
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", (client or self.client).session)
        self.assertEqual(response.context["form"].non_field_errors().as_data()[0].code, "invalid_login")
        self.assertNotContains(response, self.password)

    def exhaust_identifier(self, **kwargs):
        for _ in range(10):
            self.assert_blocked(self.post(password="incorrect", **kwargs))

    def test_admin_form_retains_django_staff_checks_and_successful_login(self):
        self.assertIs(admin.site.login_form, ThrottledAdminAuthenticationForm)
        self.assertTrue(issubclass(admin.site.login_form, AdminAuthenticationForm))
        response = self.post()
        self.assertRedirects(response, reverse("admin:index"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.staff.pk)

    def test_invalid_unknown_nonstaff_and_inactive_credentials_remain_generic(self):
        errors = []
        for username, password in ((self.staff.username, "incorrect"),
                                   ("nonexistent_fixture", self.password),
                                   (self.member.username, self.password),
                                   (self.inactive.username, self.password)):
            response = self.post(username=username, password=password)
            self.assert_blocked(response)
            errors.append(str(response.context["form"].non_field_errors()))
        self.assertEqual(len(set(errors)), 1)

    def test_ten_invalid_attempts_block_even_correct_admin_credentials(self):
        self.exhaust_identifier()
        self.assert_blocked(self.post())
        self.assertEqual(sorted(EmailRateLimit.objects.values_list("count", flat=True)), [10, 11])

    def test_new_browser_ip_and_identifier_case_do_not_reset_identifier_budget(self):
        self.exhaust_identifier(username=self.staff.username.upper())
        fresh = Client()
        self.assert_blocked(self.post(client=fresh, REMOTE_ADDR="192.0.2.42"), fresh)

    def test_member_failures_also_block_admin_login(self):
        self.exhaust_identifier(url=reverse("accounts:login"))
        self.assert_blocked(self.post())

    def test_admin_failures_also_block_member_login(self):
        self.exhaust_identifier()
        self.assert_blocked(self.post(url=reverse("accounts:login")))

    def test_ip_budget_blocks_identifier_rotation_and_untrusted_forwarding(self):
        for number in range(30):
            self.assert_blocked(self.post(username=f"unknown_fixture_{number}", password="incorrect"))
        self.assert_blocked(self.post(HTTP_X_FORWARDED_FOR="192.0.2.81"))

    def test_hourly_window_recovers_at_expiry_not_before(self):
        start = timezone.now()
        with patch("accounts.email_services.timezone.now", return_value=start):
            self.exhaust_identifier()
        with patch("accounts.email_services.timezone.now", return_value=start + timedelta(hours=1, microseconds=-1)):
            self.assert_blocked(self.post())
        with patch("accounts.email_services.timezone.now", return_value=start + timedelta(hours=1)):
            self.assertEqual(self.post().status_code, 302)
        self.assertEqual(list(EmailRateLimit.objects.values_list("count", flat=True)), [1, 1])

    def test_throttled_and_bad_password_responses_do_not_disclose_reason(self):
        invalid = self.post(password="incorrect")
        errors = str(invalid.context["form"].non_field_errors())
        with patch("accounts.email_services.request_allowed", return_value=False):
            blocked = self.post()
        self.assert_blocked(blocked)
        self.assertEqual(str(blocked.context["form"].non_field_errors()), errors)
        for key in EmailRateLimit.objects.values_list("key", flat=True):
            self.assertRegex(key, r"^[0-9a-f]{64}$")
            self.assertNotIn(self.staff.username, key)

    def test_csrf_and_safe_admin_redirect_are_preserved(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self.post(client=strict).status_code, 403)
        self.assertFalse(EmailRateLimit.objects.exists())
        response = self.client.post(reverse("admin:login"), {
            "username": self.staff.username, "password": self.password,
            "next": "https://untrusted.example/",
        })
        # Unsafe next falls back to SkillSwap's existing LOGIN_REDIRECT_URL.
        self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
