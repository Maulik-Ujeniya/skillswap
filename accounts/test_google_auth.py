"""OIDC tests use generated fixture signatures and mocked Google HTTP only."""
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core import mail
from django.db import close_old_connections
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from allauth.account.models import EmailAddress
from allauth.socialaccount.models import SocialAccount, SocialToken
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from accounts.models import EmailVerification, UserProfile
from credits.models import CreditTransaction, Wallet

User = get_user_model()
CLIENT_ID = "fixture.apps.googleusercontent.com"
PROVIDERS = {"google": {
    "SCOPE": ["openid", "email", "profile"], "AUTH_PARAMS": {"access_type": "online"},
    "OAUTH_PKCE_ENABLED": True,
    "APPS": [{"client_id": CLIENT_ID, "secret": "fixture-only-not-a-credential", "key": ""}],
}}
GOOGLE_SETTINGS = dict(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    GOOGLE_OAUTH_CLIENT_ID=CLIENT_ID,
    GOOGLE_OAUTH_CLIENT_SECRET="fixture-only-not-a-credential",
    SOCIALACCOUNT_PROVIDERS=PROVIDERS,
)


class GoogleFlowMixin:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def start(self, client=None, **fields):
        response = (client or self.client).post(reverse("google_login"), fields)
        self.assertEqual(response.status_code, 302)
        return parse_qs(urlsplit(response.url).query)

    def callback(self, client=None, params=None, **claims):
        client = client or self.client
        params = params or self.start(client)
        payload = dict(
            sub="google-fixture-subject", iss="https://accounts.google.com",
            aud=CLIENT_ID, exp=int(time.time()) + 300, iat=int(time.time()),
            email="google.member@example.com", email_verified=True,
            nonce=params["nonce"][0], given_name="Fixture", family_name="Member",
        )
        payload.update(claims)
        credential = jwt.encode(payload, self.key, algorithm="RS256", headers={"kid": "fixture"})
        response = Mock(status_code=200, ok=True)
        response.headers = {"content-type": "application/json"}
        response.json.return_value = {"access_token": "fixture-access-token", "id_token": credential, "expires_in": 300}
        # Real allauth code exchange and JWT verification; only HTTP/key fetching
        # are mocked. No provider or SMTP network request can leave this suite.
        with patch("allauth.socialaccount.providers.oauth2.client.get_adapter") as adapter, patch(
            "allauth.socialaccount.internal.jwtkit.fetch_key", return_value=("RS256", self.key.public_key())
        ):
            adapter.return_value.get_requests_session.return_value.__enter__.return_value.request.return_value = response
            result = client.get(reverse("google_callback"), {"state": params["state"][0], "code": "fixture-code"})
            self.last_token_request = adapter.return_value.get_requests_session.return_value.__enter__.return_value.request
        return result

    def assert_refused(self, response, client=None):
        self.assertRedirects(response, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, (client or self.client).session)


@override_settings(**GOOGLE_SETTINGS)
class GoogleAuthTests(GoogleFlowMixin, TestCase):
    def test_new_verified_signup_uses_existing_onboarding_once(self):
        response = self.callback()
        self.assertRedirects(response, reverse("accounts:dashboard"), fetch_redirect_response=False)
        user = User.objects.get()
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_active)
        self.assertEqual(UserProfile.objects.filter(user=user).count(), 1)
        self.assertEqual(Wallet.objects.get(user=user).balance, 5)
        self.assertEqual(CreditTransaction.objects.filter(wallet__user=user, kind="welcome").count(), 1)
        state = EmailVerification.objects.get(user=user)
        self.assertFalse(state.legacy_access)
        self.assertIsNotNone(state.verified_at)
        self.assertIsNotNone(state.welcome_sent_at)
        self.assertEqual(state.code_digest, "")
        self.assertTrue(EmailAddress.objects.get(user=user).verified)
        self.assertEqual(SocialAccount.objects.get(user=user).extra_data, {"sub": "google-fixture-subject"})
        self.assertEqual(SocialToken.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.client.session["_auth_user_backend"], "accounts.backends.VerificationStateBackend")
        self.assertEqual((user.first_name, user.last_name), ("Fixture", "Member"))
        self.assertContains(self.client.get(reverse("accounts:dashboard")), "Fixture Member")
        self.assertNotContains(self.client.get(reverse("accounts:dashboard")), user.username)

    def test_scopes_pkce_nonce_fixed_process_and_safe_callback_uri(self):
        params = self.start(scope="gmail", process="connect", access_type="offline", next="https://evil.example/")
        self.assertEqual(set(params["scope"][0].split()), {"openid", "email", "profile"})
        self.assertEqual(params["access_type"], ["online"])
        self.assertEqual(params["response_type"], ["code"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(params["redirect_uri"], ["http://testserver/auth/google/callback/"])
        self.assertTrue(params["nonce"][0])
        state = self.client.session["socialaccount_states"][params["state"][0]][0]
        self.assertEqual(state["process"], "login")
        self.assertNotIn("next", state)
        self.assertTrue(state["pkce_code_verifier"])
        self.callback(params=params)
        self.assertEqual(self.last_token_request.call_args.kwargs["data"]["code_verifier"], state["pkce_code_verifier"])

    def test_repeat_login_by_subject_does_not_duplicate_records_or_credits(self):
        self.callback()
        user = User.objects.get()
        self.client.post(reverse("accounts:logout"))
        self.callback(email="changed-at-google@example.com")
        self.assertEqual(int(self.client.session[SESSION_KEY]), user.pk)
        user.refresh_from_db()
        self.assertEqual(user.email, "google.member@example.com")
        self.assertEqual((User.objects.count(), UserProfile.objects.count(), Wallet.objects.count(), CreditTransaction.objects.count()), (1, 1, 1, 1))
        self.assertEqual(len(mail.outbox), 1)

    def test_local_email_collision_is_not_linked_or_modified(self):
        user = User.objects.create_user("local", email="GOOGLE.MEMBER@example.com", password="fixture-password")
        before = user.password
        self.assert_refused(self.callback())
        user.refresh_from_db()
        self.assertEqual(user.password, before)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(SocialAccount.objects.count(), 0)
        self.assertFalse(EmailVerification.objects.filter(user=user).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_pending_manual_account_is_not_activated_or_linked(self):
        user = User.objects.create_user("pending", email="google.member@example.com", is_active=False)
        state = EmailVerification.objects.create(user=user, email=user.email, legacy_access=False)
        self.assert_refused(self.callback())
        user.refresh_from_db()
        state.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(state.verified_at)
        self.assertEqual(SocialAccount.objects.count(), 0)

    def test_username_collision_uses_a_new_generated_username(self):
        User.objects.create_user("member_" + "a" * 20)
        with patch("accounts.google_auth.secrets.token_hex", side_effect=["a" * 20, "b" * 20]):
            self.callback()
        self.assertEqual(SocialAccount.objects.get().user.username, "member_" + "b" * 20)

    def test_inactive_social_user_cannot_login_or_receive_more_credits(self):
        self.callback()
        user = User.objects.get()
        self.client.post(reverse("accounts:logout"))
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.assert_refused(self.callback())
        self.assertEqual(CreditTransaction.objects.count(), 1)

    def test_local_verification_mismatch_is_not_bypassed(self):
        self.callback()
        self.client.post(reverse("accounts:logout"))
        User.objects.update(email="out-of-band@example.com")
        self.assert_refused(self.callback())
        self.assertEqual(EmailVerification.objects.get().email, "google.member@example.com")

    def test_unverified_and_malformed_identities_fail_closed(self):
        for claims in ({"email_verified": False}, {"email_verified": "true"}, {"email": "invalid"}, {"sub": ""}, {"nonce": "wrong"}):
            with self.subTest(claims=claims):
                self.assert_refused(self.callback(**claims))
        self.assertEqual(User.objects.count(), 0)

    def test_expired_wrong_audience_issuer_and_signature_are_rejected(self):
        for claims in ({"exp": int(time.time()) - 5}, {"aud": "different-client"}, {"iss": "https://evil.example"}):
            with self.subTest(claims=claims):
                self.assert_refused(self.callback(**claims))
        with patch("accounts.google_auth._verify_and_decode", side_effect=OAuth2Error("fixture signature error")):
            self.assert_refused(self.callback())
        self.assertEqual(User.objects.count(), 0)

    def test_missing_id_token_is_rejected_without_userinfo_fallback(self):
        params = self.start()
        with patch("accounts.google_auth.VerifiedGoogleAdapter.get_access_token_data", return_value={"access_token": "fixture-only"}):
            response = self.client.get(reverse("google_callback"), {"state": params["state"][0], "code": "fixture-code"})
        self.assert_refused(response)
        self.assertEqual(User.objects.count(), 0)

    def test_unknown_expired_and_other_browser_state_do_not_exchange_code(self):
        params = self.start()
        with patch("accounts.google_auth.VerifiedGoogleAdapter.get_access_token_data") as exchange:
            for client, state in ((self.client, "unknown"), (Client(), params["state"][0])):
                self.assert_refused(client.get(reverse("google_callback"), {"state": state, "code": "fixture-code"}), client)
            session = self.client.session
            state = session["socialaccount_states"][params["state"][0]]
            state[1] = time.time() - 601
            session.save()
            self.assert_refused(self.client.get(reverse("google_callback"), {"state": params["state"][0], "code": "fixture-code"}))
            exchange.assert_not_called()

    def test_cancel_and_provider_error_are_generic_and_consume_state(self):
        for error in ("access_denied", "server_error"):
            params = self.start()
            self.assert_refused(self.client.get(reverse("google_callback"), {"state": params["state"][0], "error": error}))
            self.assertNotIn(params["state"][0], self.client.session.get("socialaccount_states", {}))
        self.assertEqual(User.objects.count(), 0)

    def test_replayed_callback_does_not_exchange_or_duplicate(self):
        params = self.start()
        self.callback(params=params)
        self.client.post(reverse("accounts:logout"))
        with patch("accounts.google_auth.VerifiedGoogleAdapter.get_access_token_data") as exchange:
            self.assert_refused(self.client.get(reverse("google_callback"), {"state": params["state"][0], "code": "fixture-code"}))
            exchange.assert_not_called()
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(CreditTransaction.objects.count(), 1)

    def test_safe_next_is_preserved(self):
        self.assertRedirects(self.callback(params=self.start(next=reverse("skills:my_skills"))), reverse("skills:my_skills"), fetch_redirect_response=False)

    def test_authenticated_user_cannot_connect_or_switch_accounts(self):
        user = User.objects.create_user("already")
        self.client.force_login(user)
        for method, url in ((self.client.post, "google_login"), (self.client.get, "google_callback")):
            self.assertRedirects(method(reverse(url)), reverse("accounts:dashboard"), fetch_redirect_response=False)
        self.assertEqual(SocialAccount.objects.count(), 0)

    def test_start_is_post_only_and_csrf_protected(self):
        self.assertEqual(self.client.get(reverse("google_login")).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("google_login")).status_code, 403)
        client.get(reverse("accounts:login"))
        response = client.post(reverse("google_login"), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertEqual(urlsplit(response.url).hostname, "accounts.google.com")

    def test_missing_configuration_keeps_manual_auth_and_disabled_action(self):
        with override_settings(GOOGLE_OAUTH_CLIENT_ID="", GOOGLE_OAUTH_CLIENT_SECRET=""):
            for url in ("accounts:login", "accounts:register"):
                response = self.client.get(reverse(url))
                self.assertContains(response, "Continue with Google")
                self.assertContains(response, 'disabled aria-describedby="google-unavailable"')
                self.assertNotContains(response, 'action="/auth/google/"')
            self.assert_refused(self.client.post(reverse("google_login")))
            self.assert_refused(self.client.get(reverse("google_callback")))

    def test_enabled_actions_are_separate_csrf_protected_forms(self):
        for url in ("accounts:login", "accounts:register"):
            response = self.client.get(reverse(url))
            self.assertContains(response, 'action="/auth/google/"')
            self.assertContains(response, "csrfmiddlewaretoken", count=2)
            self.assertContains(response, "Continue with Google")
        self.assertNotContains(self.client.get(reverse("accounts:password_reset")), "Continue with Google")

    def test_google_button_uses_official_artwork_and_accessible_label_in_both_states(self):
        for available in (True, False):
            with override_settings(GOOGLE_OAUTH_CLIENT_ID=CLIENT_ID if available else ""):
                for route in ("accounts:login", "accounts:register"):
                    response = self.client.get(reverse(route))
                    self.assertContains(response, '<span class="google-auth-label">Continue with Google</span>', html=True)
                    self.assertContains(response, 'class="google-auth-icon"', count=1)
                    self.assertContains(response, 'aria-hidden="true" focusable="false"')
                    for colour in ("#EA4335", "#4285F4", "#FBBC05", "#34A853"):
                        self.assertContains(response, f'fill="{colour}"')
                    self.assertNotContains(response, 'google-auth-mark')
                    self.assertNotContains(response, 'gsi/client')
                    self.assertNotContains(response, 'fonts.googleapis.com')
                    if available:
                        self.assertContains(response, '<button class="google-auth-button" type="submit">')
                    else:
                        self.assertContains(response, 'disabled aria-describedby="google-unavailable"')

    def test_welcome_delivery_failure_rolls_back_all_signup_records(self):
        with patch("accounts.google_auth.send_template", side_effect=RuntimeError("transport error must not appear")):
            self.assert_refused(self.callback())
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(SocialAccount.objects.count(), 0)
        self.assertEqual(UserProfile.objects.count(), 0)
        self.assertEqual(Wallet.objects.count(), 0)
        self.assertEqual(CreditTransaction.objects.count(), 0)


@override_settings(**GOOGLE_SETTINGS)
class ConcurrentGoogleTests(GoogleFlowMixin, TransactionTestCase):
    def test_independent_callbacks_for_same_subject_create_one_onboarding(self):
        clients = [Client(), Client()]
        params = [self.start(client) for client in clients]
        barrier = Barrier(2)

        # Patch the real token endpoint once around both threads; each response
        # carries the corresponding nonce from its authorization code.
        tokens = {}
        for index in range(2):
            payload = dict(sub="concurrent-subject", iss="https://accounts.google.com", aud=CLIENT_ID,
                           exp=int(time.time()) + 300, iat=int(time.time()), email="concurrent@example.com",
                           email_verified=True, nonce=params[index]["nonce"][0])
            tokens[params[index]["state"][0]] = jwt.encode(payload, self.key, algorithm="RS256", headers={"kid": "fixture"})

        def token_data(adapter, request, app, client, pkce_code_verifier=None):
            return {"access_token": "fixture-only", "id_token": tokens[request.GET["state"]]}

        def callback(index):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return clients[index].get(reverse("google_callback"), {"state": params[index]["state"][0], "code": "fixture-code"}).status_code
            finally:
                close_old_connections()

        with patch("accounts.google_auth.VerifiedGoogleAdapter.get_access_token_data", new=token_data), patch(
            "allauth.socialaccount.internal.jwtkit.fetch_key", return_value=("RS256", self.key.public_key())
        ), ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(list(executor.map(callback, range(2))), [302, 302])
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(SocialAccount.objects.count(), 1)
        self.assertEqual(UserProfile.objects.count(), 1)
        self.assertEqual(Wallet.objects.get().balance, 5)
        self.assertEqual(CreditTransaction.objects.count(), 1)
