from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import SESSION_KEY, get_user_model
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.core import mail
import re


User = get_user_model()
TEST_PASSWORD = "Rivers!Quartz9-Maple"


def registration_data(**overrides):
    return {
        "username": "newmember",
        "email": "newmember@example.com",
        "password1": TEST_PASSWORD,
        "password2": TEST_PASSWORD,
        **overrides,
    }


class RegistrationTests(TestCase):
    def test_registration_page(self):
        response = self.client.get(reverse("accounts:register"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/register.html")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_success_creates_normal_user_with_hashed_password(self):
        response = self.client.post(
            reverse("accounts:register"),
            registration_data(email="NewMember@Example.COM", is_staff="true", is_superuser="true"),
            follow=True,
        )
        self.assertRedirects(response, reverse("accounts:verify_email"))
        self.assertContains(response, "six-digit code")
        user = User.objects.get(username="newmember")
        self.assertEqual(user.email, "newmember@example.com")
        self.assertTrue(user.check_password(TEST_PASSWORD))
        self.assertNotEqual(user.password, TEST_PASSWORD)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_active)
        self.assertIsNone(user.email_verification.verified_at)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_duplicate_username_including_case_is_rejected(self):
        User.objects.create_user(username="NewMember", email="other@example.com")
        for username in ["NewMember", "newmember"]:
            with self.subTest(username=username):
                response = self.client.post(reverse("accounts:register"), registration_data(username=username))
                self.assertRedirects(response, reverse("accounts:verify_email"))
        self.assertEqual(User.objects.count(), 1)

    def test_duplicate_email_including_case_is_rejected(self):
        User.objects.create_user(username="existing", email="Member@Example.com")
        for email in ["Member@Example.com", "member@example.com"]:
            with self.subTest(email=email):
                response = self.client.post(reverse("accounts:register"), registration_data(email=email))
                self.assertRedirects(response, reverse("accounts:verify_email"))
        self.assertEqual(User.objects.count(), 1)

    def test_invalid_username_and_email_are_rejected(self):
        response = self.client.post(
            reverse("accounts:register"), registration_data(username="invalid username!", email="not-an-email")
        )
        self.assertIn("username", response.context["form"].errors)
        self.assertIn("email", response.context["form"].errors)
        self.assertFalse(User.objects.exists())

    def test_email_is_required(self):
        response = self.client.post(reverse("accounts:register"), registration_data(email=""))
        self.assertFormError(response.context["form"], "email", "This field is required.")
        self.assertFalse(User.objects.exists())

    def test_mismatched_passwords_are_rejected_and_not_redisplayed(self):
        response = self.client.post(
            reverse("accounts:register"), registration_data(password2="Different!Pass92")
        )
        self.assertIn("password2", response.context["form"].errors)
        self.assertNotContains(response, TEST_PASSWORD)
        self.assertFalse(User.objects.exists())

    def test_password_validators_reject_weak_password(self):
        response = self.client.post(
            reverse("accounts:register"), registration_data(password1="123", password2="123")
        )
        self.assertIn("password2", response.context["form"].errors)
        self.assertFalse(User.objects.exists())

    def test_empty_submission_has_required_errors(self):
        response = self.client.post(reverse("accounts:register"), {})
        self.assertEqual(set(response.context["form"].errors), {"username", "email", "password1", "password2"})
        self.assertFalse(User.objects.exists())

    def test_registration_requires_csrf(self):
        response = Client(enforce_csrf_checks=True).post(reverse("accounts:register"), registration_data())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.exists())

    def test_authenticated_user_cannot_create_another_account(self):
        user = User.objects.create_user(username="existing")
        self.client.force_login(user)
        for method in [self.client.get, self.client.post]:
            response = method(reverse("accounts:register"), registration_data())
            self.assertRedirects(response, reverse("accounts:dashboard"))
        self.assertEqual(User.objects.count(), 1)


class AuthenticationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="member", email="member@example.com", password=TEST_PASSWORD)

    def log_in(self, **extra):
        return self.client.post(reverse("accounts:login"), {"username": "member", "password": TEST_PASSWORD, **extra})

    def test_login_page(self):
        response = self.client.get(reverse("accounts:login"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/login.html")

    def test_successful_login_and_dashboard(self):
        self.assertRedirects(self.log_in(), reverse("accounts:dashboard"), fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, "Hello, member.")
        self.assertContains(response, "Welcome back to SkillSwap.")
        self.assertContains(response, 'action="/logout/"')
        self.assertTemplateUsed(response, "accounts/dashboard.html")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_invalid_credentials_do_not_log_in(self):
        response = self.client.post(reverse("accounts:login"), {"username": "member", "password": "incorrect"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].non_field_errors())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_inactive_user_cannot_log_in(self):
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        response = self.log_in()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_dashboard_requires_login_and_preserves_destination(self):
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertRedirects(response, reverse("accounts:login") + "?next=/dashboard/")
        self.assertContains(self.client.get(response.url), 'name="next" value="/dashboard/"')

    def test_login_honors_local_next(self):
        self.assertRedirects(self.log_in(next="/dashboard/?welcome=1"), "/dashboard/?welcome=1")

    def test_login_rejects_external_next(self):
        self.assertRedirects(self.log_in(next="https://example.org/"), reverse("accounts:dashboard"))

    def test_post_logout_clears_session_and_protects_dashboard(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse("accounts:logout"), follow=True)
        self.assertRedirects(response, reverse("core:home"))
        self.assertContains(response, "You have been logged out.")
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.client.get(reverse("accounts:dashboard")).status_code, 302)

    def test_get_logout_cannot_end_session(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("accounts:logout")).status_code, 405)
        self.assertIn(SESSION_KEY, self.client.session)

    def test_login_and_logout_require_csrf(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("accounts:login"), {"username": "member", "password": TEST_PASSWORD}).status_code, 403)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse("accounts:logout")).status_code, 403)
        self.assertIn(SESSION_KEY, client.session)

    def test_browser_csrf_flow_for_registration_login_and_logout(self):
        client = Client(enforce_csrf_checks=True)
        client.get(reverse("accounts:register"))
        response = client.post(reverse("accounts:register"), {
            **registration_data(), "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertRedirects(response, reverse("accounts:verify_email"))
        code = re.search(r"(?m)^[0-9]{6}$", mail.outbox[-1].body).group()
        response = client.post(reverse("accounts:verify_email"), {
            "email": "newmember@example.com", "code": code,
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertRedirects(response, reverse("accounts:login"))
        response = client.post(reverse("accounts:login"), {
            "username": "newmember", "password": TEST_PASSWORD,
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertRedirects(response, reverse("accounts:dashboard"))
        response = client.post(reverse("accounts:logout"), {
            "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertRedirects(response, reverse("core:home"))
        self.assertNotIn(SESSION_KEY, client.session)

    def test_guest_navigation_has_working_authentication_links(self):
        response = self.client.get(reverse("core:home"))
        self.assertContains(response, 'href="/login/"')
        self.assertContains(response, 'href="/register/"')
        self.assertNotContains(response, 'action="/logout/"')


class ConcurrentRegistrationTests(TransactionTestCase):
    def test_concurrent_duplicate_emails_create_only_one_account(self):
        barrier = Barrier(2)

        def submit(index):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                response = Client().post(reverse("accounts:register"), registration_data(
                    username=f"member{index}", email="Shared@Example.com" if index else "shared@example.com",
                ))
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(submit, range(2)))
        self.assertEqual(sorted(statuses), [302, 302])
        self.assertEqual(User.objects.count(), 1)
