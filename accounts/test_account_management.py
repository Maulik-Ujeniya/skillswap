"""Account changes use isolated fixtures and locmem mail, never live credentials."""
import re
from datetime import timedelta
from unittest.mock import patch

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .account_services import confirm_account_email, request_email_challenge
from .email_services import EmailDeliveryError
from .identity import clean_name, friendly_name
from .models import EmailVerification
from .test_google_auth import GOOGLE_SETTINGS, GoogleFlowMixin
from credits.models import Wallet

User = get_user_model()
PASSWORD = "Account-fixture-pass-891!"
NEW_PASSWORD = "Updated-fixture-pass-572!"


def last_code():
    return re.search(r"\b[0-9]{6}\b", mail.outbox[-1].body).group()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AccountManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("original_login", email="owner@example.com", password=PASSWORD)
        cls.other = User.objects.create_user("other_login", email="other@example.com", password=PASSWORD)
        EmailVerification.objects.create(user=cls.user, email=cls.user.email,
                                         legacy_access=False, verified_at=timezone.now())

    def setUp(self):
        self.client.force_login(self.user)

    def send(self, email="new@example.com", **extra):
        return self.client.post(reverse("accounts:account_email"), {
            "action": "send", "email": email, "current_password": PASSWORD, **extra,
        })

    def confirm(self, code=None, **extra):
        return self.client.post(reverse("accounts:account_email"), {
            "action": "confirm", "code": code or last_code(), **extra,
        })

    def password_proof(self):
        self.assertEqual(self.client.post("/account/password/", {"action": "send_code"}).status_code, 302)
        self.assertEqual(self.client.post("/account/password/", {"action": "verify_code", "code": last_code()}).status_code, 302)

    def test_email_login_is_case_insensitive_and_legacy_username_remains(self):
        for identifier in ("OWNER@EXAMPLE.COM", "original_login"):
            with self.subTest(identifier=identifier):
                self.assertEqual(authenticate(username=identifier, password=PASSWORD).pk, self.user.pk)

    def test_duplicate_email_is_denied_but_distinct_username_still_works(self):
        User.objects.filter(pk=self.other.pk).update(email=self.user.email.upper())
        self.assertIsNone(authenticate(username=self.user.email, password=PASSWORD))
        self.assertEqual(authenticate(username=self.user.username, password=PASSWORD).pk, self.user.pk)

    def test_username_email_cross_collision_fails_closed_without_fallback(self):
        User.objects.filter(pk=self.other.pk).update(username=self.user.email)
        self.assertIsNone(authenticate(username=self.user.email, password=PASSWORD))

    def test_pending_inactive_and_wrong_password_have_generic_login_failure(self):
        self.client.logout()
        for identifier, password in (("unknown@example.com", PASSWORD), (self.user.email, "wrong")):
            response = self.client.post("/login/", {"username": identifier, "password": password})
            self.assertIn("invalid_login", [e.code for e in response.context["form"].non_field_errors().as_data()])
        EmailVerification.objects.filter(user=self.user).update(verified_at=None)
        self.assertIsNone(authenticate(username=self.user.email, password=PASSWORD))
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertIsNone(authenticate(username=self.user.username, password=PASSWORD))

    def test_login_throttle_and_safe_next_redirect(self):
        self.client.logout()
        with patch("accounts.email_services.request_allowed", return_value=False):
            response = self.client.post("/login/", {"username": self.user.email, "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        response = self.client.post("/login/", {"username": self.user.email, "password": PASSWORD, "next": "https://evil.example/"})
        self.assertRedirects(response, "/dashboard/", fetch_redirect_response=False)

    def test_private_status_is_truthful_and_public_profile_never_shows_email(self):
        self.assertContains(self.client.get("/profile/"), "Verified")
        self.assertContains(self.client.get("/profile/"), self.user.email)
        self.assertNotContains(self.client.get(reverse("reviews:profile", args=[self.user.pk])), self.user.email)
        EmailVerification.objects.filter(user=self.user).update(legacy_access=True, verified_at=None)
        self.assertContains(self.client.get("/profile/"), "Pending verification")
        EmailVerification.objects.filter(user=self.user).delete()
        self.assertContains(self.client.get("/profile/"), "Pending verification")

    def test_profile_edits_names_but_not_identity_email_or_permissions(self):
        self.client.post("/profile/edit/", {"first_name": "Asha", "last_name": "Patel", "bio": "My story",
                                              "email": "attacker@example.com", "username": "changed", "is_staff": "1", "user": self.other.pk})
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.last_name), ("Asha", "Patel"))
        self.assertEqual((self.user.username, self.user.email, self.user.is_staff), ("original_login", "owner@example.com", False))
        self.assertContains(self.client.get("/profile/"), "Asha Patel")
        self.assertEqual(self.other.profile.bio, "")
        self.assertEqual(Wallet.objects.get(user=self.user).balance, 5)

    def test_display_name_rejects_markup_and_email(self):
        self.assertEqual(clean_name("जया पटेल"), "जया पटेल")
        for name in ("<script>bad</script>", "private@example.com"):
            response = self.client.post("/profile/edit/", {"first_name": name})
            self.assertIn("first_name", response.context["form"].errors)

    def test_change_keeps_original_until_one_time_proof_and_updates_allauth(self):
        reset_token = default_token_generator.make_token(self.user)
        original_verified_at = EmailVerification.objects.get(user=self.user).verified_at
        self.assertEqual(self.send().status_code, 302)
        code = last_code()
        self.user.refresh_from_db()
        state = EmailVerification.objects.get(user=self.user)
        self.assertEqual((self.user.email, state.email, state.pending_email), ("owner@example.com", "owner@example.com", "new@example.com"))
        self.assertIsNotNone(state.verified_at)
        self.assertEqual(state.verified_at, original_verified_at)
        self.assertNotEqual(state.code_digest, code)
        self.assertContains(self.client.get("/profile/"), "Verified")
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.confirm(code).status_code, 302)
        self.user.refresh_from_db()
        state.refresh_from_db()
        self.assertEqual((self.user.email, state.email, state.pending_email), ("new@example.com", "new@example.com", ""))
        self.assertTrue(EmailAddress.objects.get(user=self.user).verified)
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=code))
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        self.assertEqual(mail.outbox[1].to, ["owner@example.com"])
        self.assertNotIn(code, mail.outbox[1].body)
        self.assertEqual(authenticate(username="NEW@example.com", password=PASSWORD).pk, self.user.pk)
        self.assertIsNone(authenticate(username="owner@example.com", password=PASSWORD))
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)
        self.assertFalse(default_token_generator.check_token(self.user, reset_token))

    def test_wrong_password_or_occupied_address_cannot_start_change(self):
        for email, password in (("new@example.com", "wrong"), (self.other.email.upper(), PASSWORD)):
            self.assertEqual(self.send(email, current_password=password).status_code, 200)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(EmailVerification.objects.get(user=self.user).pending_email, "")

    def test_allauth_address_collision_is_rejected_without_linking(self):
        EmailAddress.objects.create(user=self.other, email="reserved@example.com", verified=True)
        self.assertEqual(self.send("reserved@example.com").status_code, 200)
        self.assertEqual(SocialAccount.objects.count(), 0)
        self.assertEqual(mail.outbox, [])

    def test_expired_or_five_wrong_codes_do_not_replace_original(self):
        self.send()
        code = last_code()
        for _ in range(5):
            self.confirm("000000" if code != "000000" else "111111")
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=code))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.send()
        code = last_code()
        with patch("accounts.account_services.timezone.now", return_value=timezone.now() + timedelta(minutes=11)):
            self.assertFalse(confirm_account_email(user_id=self.user.pk, code=code))

    def test_resend_cooldown_and_replacement_invalidate_old_code(self):
        self.send()
        old = last_code()
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.send()
        self.assertNotEqual(old, last_code())
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=old))
        self.assertEqual(self.confirm().status_code, 302)

    def test_hourly_limit_and_failed_send_preserve_existing_evidence(self):
        state = EmailVerification.objects.get(user=self.user)
        state.send_window_start, state.send_count = timezone.now(), 5
        state.save()
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(mail.outbox, [])
        state.send_count = 0
        state.save()
        with patch("django.core.mail.EmailMultiAlternatives.send", side_effect=RuntimeError("private transport failure")):
            self.assertEqual(self.send().status_code, 200)
        state.refresh_from_db()
        self.assertEqual(state.pending_email, "")
        self.assertIsNotNone(state.verified_at)
        self.assertEqual(state.send_count, 0)

    def test_address_claimed_while_pending_fails_safely(self):
        self.send()
        User.objects.filter(pk=self.other.pk).update(email="new@example.com")
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=last_code()))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")

    def test_password_change_invalidates_otp_and_other_sessions_but_keeps_current(self):
        self.send()
        code = last_code()
        other_client = Client()
        other_client.force_login(self.user)
        old_session = self.client.session.session_key
        response = self.client.post("/account/password/", {"old_password": PASSWORD,
            "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertRedirects(response, "/profile/", fetch_redirect_response=False)
        self.assertNotEqual(self.client.session.session_key, old_session)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)
        self.assertEqual(other_client.get("/dashboard/").status_code, 302)
        self.assertIsNone(authenticate(username=self.user.username, password=PASSWORD))
        self.assertEqual(authenticate(username=self.user.username, password=NEW_PASSWORD).pk, self.user.pk)
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=code))

    def test_invalid_password_change_does_not_modify_password(self):
        response = self.client.post("/account/password/", {"old_password": "wrong", "new_password1": NEW_PASSWORD, "new_password2": "different"})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_actions_are_private_csrf_protected_and_ignore_target_user(self):
        anonymous = Client()
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.user)
        for url in ("/account/email/", "/account/password/"):
            self.assertEqual(anonymous.get(url).status_code, 302)
            self.assertEqual(protected.post(url, {}).status_code, 403)
            response = self.client.get(url)
            self.assertIn("no-store", response.headers["Cache-Control"])
        self.send(user=self.other.pk)
        self.confirm(user=self.other.pk)
        self.other.refresh_from_db()
        self.assertEqual(self.other.email, "other@example.com")

    def test_legacy_current_email_verification_preserves_access_and_welcome_credits(self):
        EmailVerification.objects.filter(user=self.user).update(legacy_access=True, verified_at=None)
        self.client.post("/account/email/", {"action": "verify_current", "current-current_password": PASSWORD})
        self.confirm(action="confirm_current")
        state = EmailVerification.objects.get(user=self.user)
        self.assertFalse(state.legacy_access)
        self.assertIsNotNone(state.verified_at)
        self.assertEqual(Wallet.objects.get(user=self.user).transactions.count(), 1)
        self.assertEqual(len(mail.outbox), 1)  # No repeated welcome mail.

    def test_passwordless_account_requires_fresh_current_email_proof(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.client.force_login(self.user)
        self.assertEqual(self.send(current_password="").status_code, 200)
        self.assertContains(self.client.get("/account/password/"), "Send password code")
        self.password_proof()
        self.assertContains(self.client.get("/account/password/"), "Save password")
        response = self.client.post("/account/password/", {"action": "email_password", "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))
        self.assertNotIn("account_email_proof", self.client.session)

    def test_expired_proof_cannot_set_google_password(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.client.force_login(self.user)
        self.password_proof()
        with patch("accounts.account_services.timezone.now", return_value=timezone.now() + timedelta(minutes=11)):
            self.assertEqual(self.client.post("/account/password/", {"action": "email_password", "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}).status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())

    def test_passwordless_email_change_requires_proof_of_both_addresses(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.client.force_login(self.user)
        self.password_proof()
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.send(current_password="").status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")
        self.assertEqual(self.confirm().status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertNotIn("account_email_proof", self.client.session)
        self.assertFalse(self.user.has_usable_password())

    def test_same_email_change_rejected_without_otp_and_pending_address_masked(self):
        response = self.send(self.user.email.upper())
        self.assertContains(response, "already your current email")
        self.assertEqual(mail.outbox, [])
        self.send("private-target@example.test")
        response = self.client.get("/account/email/")
        self.assertContains(response, "p***@example.test")
        self.assertNotContains(response, "private-target@example.test")
        self.assertContains(response, "New email address")
        self.assertEqual(response.context["form"]["email"].value(), None)

    def test_active_pending_address_reservation_prevents_second_claim(self):
        EmailVerification.objects.create(user=self.other, email=self.other.email,
            pending_email="reserved@example.test", code_digest="reserved-digest",
            expires_at=timezone.now() + timedelta(minutes=5))
        self.assertEqual(self.send("reserved@example.test").status_code, 200)
        self.assertEqual(mail.outbox, [])

    def test_password_email_code_requires_verified_current_address_not_legacy_access(self):
        EmailVerification.objects.filter(user=self.user).update(verified_at=None, legacy_access=True)
        response = self.client.post("/account/password/", {"action": "send_code", "email": "attacker@example.test"})
        self.assertContains(response, "CURRENT VERIFIED")
        self.assertEqual(mail.outbox, [])

    def test_password_code_goes_only_to_current_email_and_replaces_pending_change(self):
        self.send()
        change_code = last_code()
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.client.post("/account/password/", {"action": "send_code", "email": "attacker@example.test"})
        self.assertEqual(mail.outbox[-1].to, ["owner@example.com"])
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=change_code))
        self.assertEqual(EmailVerification.objects.get(user=self.user).pending_email, "")

    def test_password_email_method_requires_code_before_new_fields(self):
        response = self.client.get("/account/password/")
        self.assertContains(response, "Method A")
        self.assertContains(response, "Method B")
        # Only Method A renders new-password fields before an email grant exists.
        self.assertContains(response, 'name="new_password1"', count=1)
        response = self.client.post("/account/password/", {"action": "email_password",
            "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertContains(response, "Authorization may have expired")
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))

    def test_password_email_success_invalidates_other_sessions_and_authorization(self):
        second = Client()
        second.force_login(self.user)
        self.password_proof()
        proof = self.client.session["account_email_proof"]
        response = self.client.post("/account/password/", {"action": "email_password",
            "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertRedirects(response, "/profile/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)
        self.assertEqual(second.get("/dashboard/").status_code, 302)
        self.assertIsNone(authenticate(username=self.user.email, password=PASSWORD))
        self.assertEqual(authenticate(username=self.user.email, password=NEW_PASSWORD).pk, self.user.pk)
        self.assertNotIn("account_email_proof", self.client.session)
        self.assertEqual(EmailVerification.objects.get(user=self.user).code_digest, "")
        from .account_services import proof_valid
        self.user.refresh_from_db()
        self.assertFalse(proof_valid(self.user, proof))
        self.assertEqual(Wallet.objects.get(user=self.user).balance, 5)

    def test_email_authorization_is_consumed_globally_not_just_session_local(self):
        self.password_proof()
        grant = self.client.session["account_email_proof"]
        second = Client()
        second.force_login(self.user)
        session = second.session
        session["account_email_proof"] = grant
        session.save()
        self.client.post("/account/password/", {"action": "email_password",
            "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        # Even a copied grant cannot be reused after an independently authenticated login.
        second.force_login(User.objects.get(pk=self.user.pk))
        response = second.post("/account/password/", {"action": "email_password",
            "new_password1": PASSWORD, "new_password2": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(NEW_PASSWORD))

    def test_password_otp_wrong_attempts_expiry_replay_and_purpose_isolation(self):
        from .account_services import confirm_password_code
        self.send()
        self.assertIsNone(confirm_password_code(user_id=self.user.pk, code=last_code()))
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.client.post("/account/password/", {"action": "send_code"})
        code = last_code()
        self.assertFalse(confirm_account_email(user_id=self.user.pk, code=code))
        with patch("accounts.account_services.timezone.now", return_value=timezone.now() + timedelta(minutes=11)):
            self.assertIsNone(confirm_password_code(user_id=self.user.pk, code=code))
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            self.assertIsNone(confirm_password_code(user_id=self.user.pk, code=wrong))
        self.assertIsNone(confirm_password_code(user_id=self.user.pk, code=code))
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.client.post("/account/password/", {"action": "send_code"})
        code = last_code()
        self.assertTrue(confirm_password_code(user_id=self.user.pk, code=code))
        self.assertIsNone(confirm_password_code(user_id=self.user.pk, code=code))

    def test_password_resend_throttles_and_smtp_failure_preserves_state(self):
        self.client.post("/account/password/", {"action": "send_code"})
        original = EmailVerification.objects.get(user=self.user).code_digest
        self.assertEqual(self.client.post("/account/password/", {"action": "send_code"}).status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        EmailVerification.objects.filter(user=self.user).update(sent_at=timezone.now() - timedelta(minutes=2))
        with patch("accounts.account_services.EmailMultiAlternatives.send", side_effect=RuntimeError("private transport details")):
            response = self.client.post("/account/password/", {"action": "send_code"})
        self.assertNotContains(response, "private transport details")
        self.assertEqual(EmailVerification.objects.get(user=self.user).code_digest, original)

    def test_email_password_method_retains_django_validators(self):
        self.password_proof()
        response = self.client.post("/account/password/", {"action": "email_password",
            "new_password1": "123", "new_password2": "123"})
        self.assertIn("new_password2", response.context["email_form"].errors)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(PASSWORD))
        self.assertIn("account_email_proof", self.client.session)

    def test_password_confirm_throttle_does_not_consume_code(self):
        self.client.post("/account/password/", {"action": "send_code"})
        code = last_code()
        with patch("accounts.account_views.request_allowed", return_value=False):
            self.client.post("/account/password/", {"action": "verify_code", "code": code})
        self.assertNotIn("account_email_proof", self.client.session)
        self.assertEqual(self.client.post("/account/password/", {"action": "verify_code", "code": code}).status_code, 302)

    def test_security_notice_is_post_commit_once_and_failure_cannot_undo_change(self):
        self.send()
        code = last_code()
        with patch("accounts.account_services.EmailMultiAlternatives.send", side_effect=RuntimeError("secret transport details")):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertEqual(self.confirm(code).status_code, 302)
        self.assertEqual(len(callbacks), 1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertEqual(self.confirm(code).status_code, 200)
        self.assertEqual(callbacks, [])

    def test_security_notice_not_queued_on_rollback_or_unverified_old_address(self):
        from django.db import transaction
        self.send()
        code = last_code()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            try:
                with transaction.atomic():
                    self.assertTrue(confirm_account_email(user_id=self.user.pk, code=code))
                    raise RuntimeError("rollback fixture")
            except RuntimeError:
                pass
        self.assertEqual(callbacks, [])
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "owner@example.com")
        EmailVerification.objects.filter(user=self.user).update(verified_at=None, legacy_access=True)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            self.assertTrue(confirm_account_email(user_id=self.user.pk, code=code))
        self.assertEqual(callbacks, [])

    def test_async_authentication_uses_the_same_collision_protection(self):
        from asgiref.sync import async_to_sync
        from django.contrib.auth import aauthenticate
        self.assertEqual(async_to_sync(aauthenticate)(username=self.user.email.upper(), password=PASSWORD).pk, self.user.pk)
        User.objects.filter(pk=self.other.pk).update(email=self.user.email)
        self.assertIsNone(async_to_sync(aauthenticate)(username=self.user.email, password=PASSWORD))

    def test_rate_limited_confirmation_does_not_consume_valid_code(self):
        self.send()
        code = last_code()
        with patch("accounts.account_views.request_allowed", return_value=False):
            response = self.confirm(code)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.confirm(code).status_code, 302)

    def test_expired_or_revoked_proof_does_not_change_password(self):
        self.user.set_unusable_password()
        self.user.save(update_fields=["password"])
        self.client.force_login(self.user)
        self.password_proof()
        EmailVerification.objects.filter(user=self.user).update(verified_at=None)
        # Even a legacy exemption does not make an address proven.
        EmailVerification.objects.filter(user=self.user).update(legacy_access=True)
        self.assertEqual(self.client.post("/account/password/", {"action": "email_password", "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD}).status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.has_usable_password())


@override_settings(**GOOGLE_SETTINGS)
class GoogleAccountNameTests(GoogleFlowMixin, TestCase):
    def test_repeat_google_login_after_verified_email_change_preserves_identity_and_credits(self):
        self.callback()
        user = User.objects.get()
        account_id = SocialAccount.objects.get().pk
        self.client.post("/account/password/", {"action": "send_code"})
        self.client.post("/account/password/", {"action": "verify_code", "code": last_code()})
        EmailVerification.objects.filter(user=user).update(sent_at=timezone.now() - timedelta(minutes=2))
        self.client.post("/account/email/", {"action": "send", "email": "changed@example.test"})
        self.client.post("/account/email/", {"action": "confirm", "code": last_code()})
        user.refresh_from_db()
        self.assertEqual(user.email, "changed@example.test")
        self.client.post("/logout/")
        self.callback()
        user.refresh_from_db()
        self.assertEqual(user.email, "changed@example.test")
        self.assertEqual(SocialAccount.objects.get().pk, account_id)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(Wallet.objects.get(user=user).balance, 5)
        self.assertEqual(Wallet.objects.get(user=user).transactions.count(), 1)

    def test_verified_google_names_are_readable_and_no_email_is_public(self):
        self.callback(given_name="Asha", family_name="Patel")
        user = User.objects.get()
        self.assertEqual(friendly_name(user), "Asha Patel")
        self.assertTrue(user.username.startswith("member_"))
        self.assertNotContains(self.client.get("/dashboard/"), user.username)
        self.assertNotContains(self.client.get(reverse("reviews:profile", args=[user.pk])), user.email)
        self.client.post("/profile/edit/", {"first_name": "Chosen", "last_name": "Name"})
        self.client.post("/logout/")
        self.callback(given_name="Provider", family_name="Changed")
        user.refresh_from_db()
        self.assertEqual(friendly_name(user), "Chosen Name")

    def test_invalid_provider_names_use_readable_local_part_without_raw_claim_storage(self):
        self.callback(given_name="<script>bad</script>", family_name="private@example.com", name="bad@example.com")
        user = User.objects.get()
        self.assertEqual(friendly_name(user), "google member")
        self.assertEqual(SocialAccount.objects.get().extra_data, {"sub": "google-fixture-subject"})

    def test_google_full_name_fallback_is_validated(self):
        self.callback(given_name=None, family_name=None, name="Sam Rivera")
        self.assertEqual(friendly_name(User.objects.get()), "Sam Rivera")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PendingEmailMigrationTests(TransactionTestCase):
    def test_additive_migration_preserves_legacy_identity_evidence_profile_and_ledger(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate([("accounts", "0003_email_verification")])
            targets = [node for node in leaves if node[0] != "accounts"] + [("accounts", "0003_email_verification")]
            old = executor.loader.project_state(targets).apps
            OldUser = old.get_model("auth", "User")
            OldState = old.get_model("accounts", "EmailVerification")
            OldProfile = old.get_model("accounts", "UserProfile")
            OldWallet = old.get_model("credits", "Wallet")
            OldEntry = old.get_model("credits", "CreditTransaction")
            user = OldUser.objects.create(username="migration_keeper", email="keeper@example.test", password="preserved-fixture-hash", is_staff=True, is_superuser=True)
            OldState.objects.create(user_id=user.pk, email=user.email, legacy_access=True)
            OldProfile.objects.create(user_id=user.pk, bio="Preserved biography")
            wallet = OldWallet.objects.create(user_id=user.pk, balance=5)
            OldEntry.objects.create(wallet_id=wallet.pk, kind="welcome", amount=5, description="Preserved opening credits")
            before = {m._meta.label: list(m.objects.values()) for m in (OldUser, OldState, OldProfile, OldWallet, OldEntry)}
            MigrationExecutor(connection).migrate(leaves)
            current = MigrationExecutor(connection).loader.project_state(leaves).apps
            for label, values in before.items():
                model = current.get_model(label)
                fields = list(values[0])
                self.assertEqual(list(model.objects.values(*fields)), values)
            self.assertEqual(EmailVerification.objects.get(user_id=user.pk).pending_email, "")
            self.assertIsNone(EmailVerification.objects.get(user_id=user.pk).verified_at)
        finally:
            MigrationExecutor(connection).migrate(leaves)
