"""PostgreSQL-backed security and delivery contracts; all email stays in locmem."""
import re
import runpy
from contextlib import redirect_stdout
from io import StringIO
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
from threading import Barrier
from unittest.mock import patch

from django.apps import apps
from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.db import close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .email_services import EmailDeliveryError, permit, send_code, verify_code
from .email_services import can_access
from .backends import VerificationStateBackend
from .models import EmailRateLimit, EmailVerification
from .tests import TEST_PASSWORD, registration_data

User = get_user_model()


class VerificationQueryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="query_member", email="query@example.com", password=TEST_PASSWORD)

    def test_joined_state_is_read_without_extra_queries_including_missing_state(self):
        backend = VerificationStateBackend()
        with self.assertNumQueries(1):
            user = backend.get_user(self.user.pk)
        with self.assertNumQueries(0):
            self.assertTrue(can_access(user))
            self.assertTrue(can_access(user))
        EmailVerification.objects.create(user=self.user, email=self.user.email, legacy_access=False)
        with self.assertNumQueries(1):
            user = backend.get_user(self.user.pk)
        with self.assertNumQueries(0):
            self.assertFalse(can_access(user))
            self.assertFalse(can_access(user))

    def test_verification_is_fresh_each_request_and_email_changes_revoke_access(self):
        state = EmailVerification.objects.create(user=self.user, email=self.user.email,
                                                 legacy_access=False, verified_at=timezone.now())
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        EmailVerification.objects.filter(pk=state.pk).update(verified_at=None)
        self.assertRedirects(self.client.get('/dashboard/'), reverse('accounts:verify_email'))
        EmailVerification.objects.filter(pk=state.pk).update(verified_at=timezone.now())
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        User.objects.filter(pk=self.user.pk).update(email='changed@example.com')
        self.assertRedirects(self.client.get('/dashboard/'), reverse('accounts:verify_email'))

    def test_original_backend_sessions_keep_session_key_and_security_enforcement(self):
        self.client.force_login(self.user, backend='django.contrib.auth.backends.ModelBackend')
        original_key = self.client.session.session_key
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertEqual(self.client.session.session_key, original_key)
        self.assertEqual(self.client.session['_auth_user_backend'], 'django.contrib.auth.backends.ModelBackend')
        EmailVerification.objects.create(user=self.user, email=self.user.email, legacy_access=False)
        self.assertRedirects(self.client.get('/dashboard/'), reverse('accounts:verify_email'))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_inactive_users_and_invalid_session_hash_remain_rejected(self):
        self.client.force_login(self.user)
        self.user.set_password('Changed-Private!19')
        self.user.save(update_fields=['password'])
        self.assertRedirects(self.client.get('/dashboard/'), '/login/?next=/dashboard/')
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertIsNone(VerificationStateBackend().get_user(self.user.pk))


def otp():
    return re.search(r"(?m)^[0-9]{6}$", mail.outbox[-1].body).group()


class VerificationTests(TestCase):
    def signup(self, **kwargs):
        response = self.client.post(reverse("accounts:register"), registration_data(**kwargs))
        self.assertRedirects(response, reverse("accounts:verify_email"))
        return User.objects.get(username=kwargs.get("username", "newmember"))

    def test_pending_signup_hashes_code_and_cannot_login_or_access_features(self):
        user = self.signup()
        state = user.email_verification
        self.assertFalse(user.is_active)
        self.assertFalse(state.legacy_access)
        self.assertIsNone(state.verified_at)
        self.assertEqual(len(state.code_digest), 64)
        self.assertNotIn(otp(), state.code_digest)
        self.assertAlmostEqual((state.expires_at-state.sent_at).total_seconds(), 600, delta=1)
        self.assertFalse(self.client.login(username=user.username, password=TEST_PASSWORD))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertRedirects(self.client.get('/dashboard/'), '/login/?next=/dashboard/')
        self.assertEqual(user.wallet.balance, 5)
        self.assertEqual(len(mail.outbox), 1)

    def test_verification_activates_once_and_sends_one_welcome(self):
        user = self.signup()
        code = otp()
        response = self.client.post(reverse('accounts:verify_email'), {'email': user.email.upper(), 'code': code})
        self.assertRedirects(response, reverse('accounts:login'))
        user.refresh_from_db()
        state = EmailVerification.objects.get(user=user)
        self.assertTrue(user.is_active)
        self.assertIsNotNone(state.verified_at)
        self.assertIsNotNone(state.welcome_sent_at)
        self.assertEqual(state.code_digest, '')
        self.assertIsNone(state.expires_at)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('Welcome to SkillSwap', mail.outbox[-1].subject)
        self.assertFalse(verify_code(user.email, code))
        self.assertEqual(len(mail.outbox), 2)
        self.assertTrue(self.client.login(username=user.username, password=TEST_PASSWORD))
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertEqual(user.wallet.balance, 5)

    def test_five_wrong_attempts_invalidate_even_the_correct_code(self):
        user = self.signup()
        correct = otp()
        wrong = '999999' if correct != '999999' else '000000'
        for _ in range(5):
            self.assertFalse(verify_code(user.email, wrong))
        self.assertFalse(verify_code(user.email, correct))
        state = EmailVerification.objects.get(user=user)
        self.assertEqual(state.attempts, 5)
        self.assertEqual(state.code_digest, '')
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_expired_code_is_rejected(self):
        user = self.signup()
        code = otp()
        EmailVerification.objects.filter(user=user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertFalse(verify_code(user.email, code))
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_resend_cooldown_replaces_code_and_limits_hourly_sends(self):
        user = self.signup()
        original = otp()
        self.assertFalse(send_code(user.pk))
        self.assertEqual(len(mail.outbox), 1)
        for _ in range(4):
            EmailVerification.objects.filter(user=user).update(sent_at=timezone.now()-timedelta(seconds=61))
            self.assertTrue(send_code(user.pk))
        self.assertFalse(verify_code(user.email, original))
        EmailVerification.objects.filter(user=user).update(sent_at=timezone.now()-timedelta(seconds=61))
        self.assertFalse(send_code(user.pk))
        self.assertEqual(len(mail.outbox), 5)

    def test_failed_initial_delivery_preserves_inactive_account_and_allows_retry(self):
        with patch('accounts.email_services.send_template', side_effect=RuntimeError('private SMTP diagnostic')):
            user = self.signup()
        state = EmailVerification.objects.get(user=user)
        self.assertFalse(user.is_active)
        self.assertEqual(state.code_digest, '')
        self.assertIsNone(state.sent_at)
        self.assertTrue(send_code(user.pk))

    def test_failed_replacement_preserves_last_delivered_code(self):
        user = self.signup()
        code = otp()
        EmailVerification.objects.filter(user=user).update(sent_at=timezone.now()-timedelta(seconds=61))
        with patch('accounts.email_services.send_template', side_effect=RuntimeError('secret')):
            with self.assertRaises(EmailDeliveryError):
                send_code(user.pk)
        self.assertTrue(verify_code(user.email, code))

    def test_welcome_delivery_failure_rolls_back_activation_and_can_retry(self):
        user = self.signup()
        code = otp()
        with patch('accounts.email_services.send_template', side_effect=RuntimeError('secret')):
            response = self.client.post(reverse('accounts:verify_email'), {'email': user.email, 'code': code})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'secret')
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(EmailVerification.objects.get(user=user).verified_at)
        self.assertTrue(verify_code(user.email, code))

    def test_ip_and_email_throttles_are_shared_and_identifiers_are_hashed(self):
        for _ in range(3):
            self.assertTrue(permit('qa', '192.0.2.7', 3))
        self.assertFalse(permit('qa', '192.0.2.7', 3))
        self.assertNotIn('192.0.2.7', EmailRateLimit.objects.get().key)
        EmailRateLimit.objects.update(window_start=timezone.now()-timedelta(hours=2))
        self.assertTrue(permit('qa', '192.0.2.7', 3))

    def test_resend_unknown_known_and_throttled_have_same_public_response(self):
        user = self.signup()
        known = self.client.post(reverse('accounts:resend_code'), {'email': user.email})
        unknown = self.client.post(reverse('accounts:resend_code'), {'email': 'unknown@example.com'})
        self.assertEqual((known.status_code, known.url), (unknown.status_code, unknown.url))
        for _ in range(25):
            response = self.client.post(reverse('accounts:resend_code'), {'email': user.email})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)

    def test_duplicate_email_has_same_destination_and_no_account_or_email(self):
        self.signup()
        response = self.client.post(reverse('accounts:register'), registration_data(username='different'))
        self.assertRedirects(response, reverse('accounts:verify_email'))
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotContains(self.client.get(response.url), 'already exists')

    def test_throttled_registration_cannot_create_account(self):
        for _ in range(10):
            permit('register.ip', '127.0.0.1', 10)
        response = self.client.post(reverse('accounts:register'), registration_data())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.exists())

    def test_verification_throttle_rejects_correct_code(self):
        user = self.signup()
        code = otp()
        for _ in range(20):
            permit('verify.email', user.email, 20)
        response = self.client.post(reverse('accounts:verify_email'), {'email': user.email, 'code': code})
        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_csrf_and_post_only_actions(self):
        client = Client(enforce_csrf_checks=True)
        for name in ['verify_email', 'resend_code', 'password_reset']:
            self.assertEqual(client.post(reverse('accounts:'+name), {}).status_code, 403)
        self.assertEqual(client.get(reverse('accounts:resend_code')).status_code, 405)

    def test_manual_activation_cannot_bypass_verification(self):
        user = self.signup()
        user.is_active = True
        user.save(update_fields=['is_active'])
        self.client.force_login(user)
        self.assertRedirects(self.client.get('/dashboard/'), reverse('accounts:verify_email'))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_legacy_session_and_truthful_unverified_state_are_preserved(self):
        user = User.objects.create_user(username='legacy', email='legacy@example.com', password=TEST_PASSWORD)
        state = EmailVerification.objects.create(user=user, email=user.email, legacy_access=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertIsNone(state.verified_at)
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertEqual(len(mail.outbox), 0)

    def test_no_existing_inactive_account_is_activated(self):
        user = User.objects.create_user(username='inactive', email='inactive@example.com', is_active=False)
        EmailVerification.objects.create(user=user, email=user.email, legacy_access=True)
        self.assertFalse(verify_code(user.email, '123456'))
        user.refresh_from_db()
        self.assertFalse(user.is_active)

    def test_unknown_invalid_and_malformed_codes_do_not_create_users(self):
        for code in ['123456', '<script>', '000', '１２３４５６']:
            response = self.client.post(reverse('accounts:verify_email'), {'email':'missing@example.com', 'code':code})
            self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.exists())

    def test_verification_email_uses_trusted_origin_not_request_host(self):
        with override_settings(PUBLIC_BASE_URL='https://skillswap.example', ALLOWED_HOSTS=['poison.example']):
            self.client.post(reverse('accounts:register'), registration_data(), HTTP_HOST='poison.example')
        self.assertIn('https://skillswap.example/verify-email/', mail.outbox[-1].body)
        self.assertNotIn('poison.example', mail.outbox[-1].body)

    def test_new_pages_reuse_accessible_shared_layout_and_no_cache(self):
        for name in ['verify_email', 'password_reset', 'password_reset_done', 'password_reset_complete']:
            response = self.client.get(reverse('accounts:'+name))
            self.assertEqual(response.status_code, 200)
            self.assertTemplateUsed(response, 'accounts/auth_form.html')
            self.assertTemplateUsed(response, 'ui/navigation.html')
            self.assertContains(response, 'href="#main-content"')
            self.assertIn('no-store', response.headers['Cache-Control'])
        response = self.client.get(reverse('accounts:verify_email'))
        for field in ['email', 'code']:
            self.assertContains(response, 'for="id_'+field+'"')
        self.assertContains(response, 'autocomplete="one-time-code"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')


class PasswordRecoveryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='recover', email='recover@example.com', password=TEST_PASSWORD)
        self.state = EmailVerification.objects.create(user=self.user, email=self.user.email)

    def link(self, token=None):
        return reverse('accounts:password_reset_confirm', kwargs={
            'uidb64': urlsafe_base64_encode(force_bytes(self.user.pk)),
            'token': token or default_token_generator.make_token(self.user)})

    def test_request_known_unknown_and_throttled_are_generic(self):
        responses = []
        for email in [self.user.email, 'unknown@example.com']:
            responses.append(self.client.post(reverse('accounts:password_reset'), {'email':email}))
        self.assertEqual(responses[0].url, responses[1].url)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('/password-reset/', mail.outbox[0].body)
        for _ in range(5):
            self.client.post(reverse('accounts:password_reset'), {'email':self.user.email})
        self.assertEqual(len(mail.outbox), 5)
        self.assertNotContains(self.client.get(responses[0].url), self.user.email)

    def test_reset_succeeds_once_with_django_validation_and_no_verification_claim(self):
        link = self.link()
        response = self.client.get(link, follow=True)
        self.assertTrue(response.context['validlink'])
        target = response.request['PATH_INFO']
        invalid = self.client.post(target, {'new_password1':'123', 'new_password2':'123'})
        self.assertTrue(invalid.context['form'].errors)
        password = 'New-River!Copper-932'
        response = self.client.post(target, {'new_password1':password, 'new_password2':password, 'next':'https://evil.example'})
        self.assertRedirects(response, reverse('accounts:password_reset_complete'))
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertTrue(self.user.check_password(password))
        self.assertIsNone(self.state.verified_at)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertFalse(self.client.get(link).context['validlink'])

    def test_expired_and_tampered_tokens_are_rejected(self):
        past = timezone.now()-timedelta(hours=2)
        with patch.object(default_token_generator, '_now', return_value=past.replace(tzinfo=None)):
            old = self.link()
        self.assertFalse(self.client.get(old).context['validlink'])
        self.assertFalse(self.client.get(self.link('invalid-token')).context['validlink'])

    def test_pending_inactive_unusable_and_ambiguous_email_accounts_receive_no_reset(self):
        for kind in ['inactive', 'pending', 'unusable', 'duplicate']:
            with self.subTest(kind=kind):
                mail.outbox.clear()
                if kind == 'inactive':
                    self.user.is_active=False
                    self.user.save()
                elif kind == 'pending':
                    self.user.is_active=True
                    self.user.save()
                    self.state.legacy_access=False
                    self.state.save()
                elif kind == 'unusable':
                    self.state.legacy_access=True
                    self.state.save()
                    self.user.set_unusable_password()
                    self.user.save()
                else:
                    self.user.set_password(TEST_PASSWORD)
                    self.user.save()
                    User.objects.create_user(username='duplicate', email=self.user.email)
                self.client.post(reverse('accounts:password_reset'), {'email':self.user.email})
                self.assertEqual(len(mail.outbox), 0)

    def test_delivery_failure_is_generic_without_smtp_diagnostics(self):
        with patch('django.core.mail.EmailMultiAlternatives.send', side_effect=RuntimeError('private diagnostic')):
            response = self.client.post(reverse('accounts:password_reset'), {'email':self.user.email}, follow=True)
        self.assertNotContains(response, 'private diagnostic')
        self.assertEqual(response.status_code, 200)

    def test_reset_link_uses_trusted_origin_and_does_not_send_password(self):
        with override_settings(PUBLIC_BASE_URL='https://skillswap.example', ALLOWED_HOSTS=['poison.example']):
            self.client.post(reverse('accounts:password_reset'), {'email':self.user.email}, HTTP_HOST='poison.example')
        body = mail.outbox[0].body
        self.assertIn('https://skillswap.example/password-reset/', body)
        self.assertNotIn('poison.example', body)
        self.assertNotIn(TEST_PASSWORD, body)

    def test_reset_confirm_post_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get(self.link(), follow=True)
        self.assertEqual(client.post(response.request['PATH_INFO'], {'new_password1':TEST_PASSWORD, 'new_password2':TEST_PASSWORD}).status_code, 403)


class AccountEmailChangeSafetyTests(TestCase):
    def setUp(self):
        self.root = User.objects.create_superuser(username='email_safety_admin', email='root@example.invalid')
        self.user = User.objects.create_user(username='bound_email_member', email='bound@example.invalid', password=TEST_PASSWORD)
        self.state = EmailVerification.objects.create(user=self.user, email=self.user.email,
                                                     legacy_access=False, verified_at=timezone.now())
        self.url = reverse('admin:auth_user_change', args=[self.user.pk])
        self.client.force_login(self.root)

    def update_email(self, email):
        return self.client.post(self.url, {'username': self.user.username, 'email': email,
                                          'first_name': '', 'last_name': '', 'is_active': 'on', '_save': 'Save'})

    def test_admin_cannot_detach_verified_account_and_member_keeps_access(self):
        original_verified_at = self.state.verified_at
        response = self.update_email('unproven@example.invalid')
        self.assertEqual(response.status_code, 200)
        error = response.context['adminform'].form.errors.as_data()['email'][0]
        self.assertEqual(error.code, 'verification_email_locked')
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual(self.user.email, self.state.email)
        self.assertEqual(self.state.verified_at, original_verified_at)
        self.assertTrue(self.user.check_password(TEST_PASSWORD))
        member = Client()
        member.force_login(self.user)
        self.assertEqual(member.get('/dashboard/').status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_pending_account_email_cannot_be_rebound_or_implicitly_verified(self):
        self.state.verified_at = None
        self.state.save(update_fields=['verified_at'])
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        response = self.update_email('unproven@example.invalid')
        self.assertEqual(response.status_code, 200)
        self.assertIn('email', response.context['adminform'].form.errors)
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual(self.user.email, self.state.email)
        self.assertFalse(self.user.is_active)
        self.assertIsNone(self.state.verified_at)

    def test_case_only_admin_edit_preserves_existing_email_matching_policy(self):
        response = self.update_email(self.user.email.upper())
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email.casefold(), self.state.email.casefold())
        member = Client()
        member.force_login(self.user)
        self.assertEqual(member.get('/dashboard/').status_code, 200)

    def test_admin_can_restore_bound_address_after_out_of_band_edit(self):
        User.objects.filter(pk=self.user.pk).update(email='out-of-band@example.invalid')
        member = Client()
        member.force_login(self.user)
        self.assertRedirects(member.get('/dashboard/'), reverse('accounts:verify_email'))
        response = self.update_email(self.state.email)
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual(self.user.email, self.state.email)
        self.assertIsNotNone(self.state.verified_at)
        member.force_login(self.user)
        self.assertEqual(member.get('/dashboard/').status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

    def test_legacy_email_edit_remains_supported_without_claiming_verification(self):
        self.state.legacy_access, self.state.verified_at = True, None
        self.state.save(update_fields=['legacy_access', 'verified_at'])
        self.assertEqual(self.update_email('legacy-new@example.invalid').status_code, 302)
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual(self.user.email, 'legacy-new@example.invalid')
        self.assertIsNone(self.state.verified_at)
        self.assertTrue(can_access(self.user))

    def test_admin_provisioned_account_without_state_keeps_existing_email_edit(self):
        self.state.delete()
        self.assertEqual(self.update_email('admin-provisioned@example.invalid').status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'admin-provisioned@example.invalid')
        self.assertFalse(EmailVerification.objects.filter(user=self.user).exists())

    def test_profile_edit_cannot_change_account_email_from_extra_post_fields(self):
        member = Client()
        member.force_login(self.user)
        response = member.post(reverse('accounts:profile_edit'), {'bio': 'A fixture biography', 'email': 'unproven@example.invalid'})
        self.assertRedirects(response, reverse('accounts:profile'))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, self.state.email)

    def test_management_action_cannot_edit_email_from_extra_post_fields(self):
        response = self.client.post(reverse('management:action', args=['users', self.user.pk]),
                                    {'action': 'deactivate', 'confirm': 'on', 'email': 'unproven@example.invalid'})
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.state.refresh_from_db()
        self.assertEqual(self.user.email, self.state.email)
        self.assertIsNotNone(self.state.verified_at)


class EmailSettingsTests(TestCase):
    def load(self, **extra):
        env = {'DJANGO_SECRET_KEY':'test-only-key', 'DJANGO_DEBUG':'true', 'POSTGRES_DB':'test_dummy',
               'POSTGRES_USER':'dummy', 'POSTGRES_PASSWORD':'dummy', 'POSTGRES_HOST':'localhost', **extra}
        with patch.dict('os.environ', env, clear=True), patch('dotenv.load_dotenv'):
            return runpy.run_path(str(settings.BASE_DIR/'config/settings.py'))

    def test_non_network_default_and_explicit_smtp_configuration(self):
        values = self.load()
        self.assertEqual(values['EMAIL_BACKEND'], 'django.core.mail.backends.locmem.EmailBackend')
        self.assertEqual((values['EMAIL_HOST'], values['EMAIL_PORT'], values['EMAIL_USE_TLS']), ('smtp.gmail.com',587,True))
        values = self.load(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend', EMAIL_PORT='2525', EMAIL_USE_TLS='false', EMAIL_TIMEOUT='15', EMAIL_HOST_PASSWORD='fixture-only')
        self.assertEqual(values['EMAIL_BACKEND'], 'django.core.mail.backends.smtp.EmailBackend')
        self.assertEqual(values['EMAIL_PORT'],2525)
        self.assertFalse(values['EMAIL_USE_TLS'])
        self.assertEqual(values['EMAIL_TIMEOUT'],15)
        self.assertEqual(values['EMAIL_HOST_PASSWORD'],'fixture-only')

    def test_default_delivery_never_connects_to_smtp_or_prints_message(self):
        from django.core.mail import send_mail
        output = StringIO()
        with override_settings(EMAIL_BACKEND=self.load()['EMAIL_BACKEND']), redirect_stdout(output), patch('smtplib.SMTP') as smtp:
            self.assertEqual(send_mail('Fixture subject', 'Private fixture body', 'from@example.invalid', ['to@example.invalid']), 1)
        smtp.assert_not_called()
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(len(mail.outbox), 1)

    def test_invalid_ports_booleans_timeouts_and_origins_fail_closed(self):
        for extra in [{'EMAIL_PORT':'bad'}, {'EMAIL_PORT':'0'}, {'EMAIL_PORT':'65536'}, {'EMAIL_USE_TLS':'yes'},
                      {'EMAIL_TIMEOUT':'0'}, {'EMAIL_TIMEOUT':'secret'}, {'DJANGO_PUBLIC_URL':'https://evil.example/path'},
                      {'DJANGO_PUBLIC_URL':'https://user:password@example.com'}, {'DJANGO_PUBLIC_URL':'//evil.example'}]:
            with self.subTest(keys=list(extra)):
                with self.assertRaises(ImproperlyConfigured):
                    self.load(**extra)


class EmailMigrationTests(TransactionTestCase):
    def test_backfill_preserves_existing_users_and_never_claims_verification(self):
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        executor.migrate([('accounts','0002_backfill_user_profiles')])
        try:
            old = executor.loader.project_state([('accounts','0002_backfill_user_profiles')]).apps
            OldUser = old.get_model('auth','User')
            users = [OldUser.objects.create(username='legacy'+str(i), email='shared@example.com', password='preserved', is_active=bool(i)) for i in range(2)]
            before = list(OldUser.objects.order_by('pk').values())
            MigrationExecutor(connection).migrate(leaves)
            self.assertEqual(before,list(User.objects.order_by('pk').values()))
            for user in users:
                state = EmailVerification.objects.get(user_id=user.pk)
                self.assertTrue(state.legacy_access)
                self.assertIsNone(state.verified_at)
                self.assertIsNone(state.welcome_sent_at)
                self.assertEqual(state.code_digest,'')
            migration = import_module('accounts.migrations.0003_email_verification')
            with connection.schema_editor() as editor:
                migration.preserve_existing_access(apps,editor)
            self.assertEqual(EmailVerification.objects.count(),2)
            self.assertEqual(len(mail.outbox),0)
        finally:
            MigrationExecutor(connection).migrate(leaves)


class ConcurrentVerificationTests(TransactionTestCase):
    def test_two_simultaneous_confirmations_send_only_one_welcome(self):
        self.client.post(reverse('accounts:register'),registration_data())
        code = otp()
        barrier=Barrier(2)
        def confirm(_):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return verify_code('newmember@example.com',code)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(confirm,range(2))),[False,True])
        self.assertEqual(len(mail.outbox),2)
