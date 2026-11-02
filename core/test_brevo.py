"""Only mocked HTTPS; synthetic credentials/content and no live delivery."""
import json
from http.client import HTTPException
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from django.core.mail import EmailMultiAlternatives, EmailMessage, get_connection
from django.test import SimpleTestCase, TestCase, override_settings

from . import test_deployment, test_production_preflight, test_render_configuration
from .brevo import EmailBackend, EmailTransportError, NoRedirects, ENDPOINT, BACKEND


@override_settings(BREVO_API_KEY="synthetic-key", EMAIL_TIMEOUT=10, DEFAULT_FROM_EMAIL="SkillSwap <sender@example.org>")
class BrevoTests(SimpleTestCase):
    def message(self):
        return EmailMultiAlternatives("Synthetic subject — café", "Private code and reset URL fixture",
            "SkillSwap <sender@example.org>", ["Recipient <recipient@example.org>"])

    def transport(self, status=201, body=b'{"messageId":"synthetic-id"}'):
        response = MagicMock()
        response.status = status
        response.read.return_value = body
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        return opener

    def test_plaintext_subject_addresses_and_success_count(self):
        message = self.message()
        message.cc, message.bcc, message.reply_to = ["cc@example.org"], ["bcc@example.org"], ["reply@example.org"]
        opener = self.transport()
        with patch("core.brevo.build_opener", return_value=opener) as build:
            self.assertEqual(EmailBackend().send_messages([message]), 1)
        request = opener.open.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(request.full_url, ENDPOINT)
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.get_header("Api-key"), "synthetic-key")
        self.assertEqual(payload["subject"], message.subject)
        self.assertEqual(payload["sender"], {"name": "SkillSwap", "email": "sender@example.org"})
        self.assertEqual(payload["to"], [{"name": "Recipient", "email": "recipient@example.org"}])
        for field in ("cc", "bcc"):
            self.assertEqual(payload[field], [{"email": field + "@example.org"}])
        self.assertEqual(payload["replyTo"], {"email": "reply@example.org"})
        self.assertEqual(payload["textContent"], message.body)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 10)
        self.assertIsInstance(build.call_args.args[0], NoRedirects)
        context = build.call_args.args[1]._context
        self.assertTrue(context.check_hostname)
        import ssl
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_html_alternative_and_html_only_are_preserved(self):
        for html_only in (False, True):
            message = self.message()
            if html_only:
                message.body, message.content_subtype = "<p>HTML fixture</p>", "html"
            else:
                message.attach_alternative("<p>HTML fixture</p>", "text/html")
            opener = self.transport()
            with patch("core.brevo.build_opener", return_value=opener):
                self.assertEqual(EmailBackend().send_messages([message]), 1)
            payload = json.loads(opener.open.call_args.args[0].data)
            self.assertEqual(payload["htmlContent"], "<p>HTML fixture</p>")
            self.assertEqual("textContent" in payload, not html_only)

    def test_missing_key_invalid_timeout_and_sender_fail_before_network(self):
        for override in ({"BREVO_API_KEY": ""}, {"BREVO_API_KEY": "<placeholder>"},
                         {"BREVO_API_KEY": "synthetic\nkey"}, {"EMAIL_TIMEOUT": 0}, {"EMAIL_TIMEOUT": 121},
                         {"DEFAULT_FROM_EMAIL": "bad"}, {"DEFAULT_FROM_EMAIL": "sender@example.invalid"}):
            with override_settings(**override), patch("core.brevo.build_opener") as build:
                with self.assertRaises(EmailTransportError):
                    EmailBackend().send_messages([self.message()])
                self.assertEqual(EmailBackend(fail_silently=True).send_messages([self.message()]), 0)
                build.assert_not_called()

    def test_http_auth_rate_server_and_redirect_errors_are_sanitized_without_retry(self):
        for code in (400, 401, 403, 429, 500, 503, 301, 307):
            opener = self.transport()
            with patch("core.brevo.build_opener", return_value=opener), patch("smtplib.SMTP") as smtp:
                opener.open.side_effect = HTTPError(ENDPOINT, code, "synthetic-private-key-and-token", {}, None)
                with self.assertRaises(EmailTransportError) as error:
                    EmailBackend().send_messages([self.message()])
                self.assertNotIn("synthetic-private", str(error.exception))
                self.assertIsNone(error.exception.__context__)
                self.assertEqual(opener.open.call_count, 1)
                smtp.assert_not_called()

    def test_network_timeouts_fail_silently_contract_and_no_fallback(self):
        for failure in (TimeoutError("synthetic-private"), URLError("synthetic-private"), OSError("synthetic-private")):
            opener = self.transport()
            opener.open.side_effect = failure
            with patch("core.brevo.build_opener", return_value=opener), patch("smtplib.SMTP") as smtp:
                with self.assertRaises(EmailTransportError) as error:
                    EmailBackend().send_messages([self.message()])
                self.assertNotIn("synthetic-private", str(error.exception))
                self.assertEqual(EmailBackend(fail_silently=True).send_messages([self.message()]), 0)
                smtp.assert_not_called()

    def test_http_cleanup_failure_is_suppressed_and_batch_can_continue(self):
        for cleanup_error in (None, OSError("synthetic-private-cleanup"), HTTPException("synthetic-private-cleanup")):
            error = HTTPError(ENDPOINT, 503, "synthetic-private-response", {}, None)
            error.close = MagicMock(side_effect=cleanup_error)
            opener = self.transport()
            accepted = opener.open.return_value
            opener.open.side_effect = [error, accepted]
            with self.subTest(cleanup=type(cleanup_error).__name__), \
                    patch("core.brevo.build_opener", return_value=opener), patch("smtplib.SMTP") as smtp:
                self.assertEqual(EmailBackend(fail_silently=True).send_messages([self.message(), self.message()]), 1)
                error.close.assert_called_once_with()
                self.assertEqual(opener.open.call_count, 2)
                smtp.assert_not_called()

    def test_http_cleanup_failure_preserves_sanitized_delivery_error(self):
        for status in (401, 429, 503):
            for cleanup_error in (None, OSError("synthetic-private-cleanup"), HTTPException("synthetic-private-cleanup")):
                error = HTTPError(ENDPOINT, status, "synthetic-private-response", {}, None)
                error.close = MagicMock(side_effect=cleanup_error)
                opener = self.transport()
                opener.open.side_effect = error
                with self.subTest(status=status, cleanup=type(cleanup_error).__name__), \
                        patch("core.brevo.build_opener", return_value=opener), patch("smtplib.SMTP") as smtp:
                    with self.assertRaises(EmailTransportError) as failure:
                        EmailBackend(fail_silently=False).send_messages([self.message()])
                    expected = {401: "Email provider authentication failed.", 429: "Email provider rate limit reached.",
                                503: "Email provider rejected the request or is unavailable."}[status]
                    self.assertEqual(str(failure.exception), expected)
                    self.assertIsNone(failure.exception.__context__)
                    self.assertIsNone(failure.exception.__cause__)
                    error.close.assert_called_once_with()
                    self.assertEqual(opener.open.call_count, 1)
                    smtp.assert_not_called()

    def test_malformed_acceptance_does_not_count_as_success(self):
        for body in (b'not JSON', b'{}', b'[]', b'{"messageId":null}', b'x' * 8193):
            with patch("core.brevo.build_opener", return_value=self.transport(body=body)):
                with self.assertRaises(EmailTransportError):
                    EmailBackend().send_messages([self.message()])

    def test_empty_batch_and_messages_without_recipients_do_not_connect(self):
        with patch("core.brevo.build_opener") as build:
            self.assertEqual(EmailBackend().send_messages([]), 0)
            self.assertEqual(EmailBackend().send_messages([EmailMessage("Fixture", "Body")]), 0)
            build.assert_not_called()

    def test_unsupported_options_and_header_injection_do_not_silently_drop_content(self):
        for change in ("attachment", "alternative", "header", "bcc-only"):
            message = self.message()
            if change == "attachment": message.attach("fixture.txt", "private fixture", "text/plain")
            if change == "alternative": message.attach_alternative("fixture", "text/calendar")
            if change == "header": message.subject = "subject\nInjected: synthetic-private"
            if change == "bcc-only": message.to, message.bcc = [], ["hidden@example.org"]
            with patch("core.brevo.build_opener") as build, self.assertRaises(EmailTransportError) as error:
                EmailBackend().send_messages([message])
            self.assertNotIn("synthetic-private", str(error.exception))
            build.assert_not_called()

    def test_redirect_handler_never_follows_redirect(self):
        self.assertIsNone(NoRedirects().redirect_request(None, None, 307, "", {}, "https://untrusted.example.invalid"))

    def test_explicit_backend_selection_and_local_compatibility(self):
        self.assertEqual(test_deployment.ProductionSettingsTests().load(DJANGO_DEBUG="true")["EMAIL_BACKEND"],
                         "django.core.mail.backends.locmem.EmailBackend")
        with override_settings(EMAIL_BACKEND=BACKEND), patch("core.brevo.build_opener", return_value=self.transport()):
            self.assertEqual(self.message().send(), 1)
            self.assertIsInstance(get_connection(), EmailBackend)

    def test_production_settings_and_preflight_accept_only_configured_brevo(self):
        from django.core.exceptions import ImproperlyConfigured
        for key in (None, "", "<placeholder>"):
            with self.assertRaises(ImproperlyConfigured):
                test_deployment.ProductionSettingsTests().load(EMAIL_BACKEND=BACKEND, BREVO_API_KEY=key)
        values = test_deployment.ProductionSettingsTests().load(EMAIL_BACKEND=BACKEND, BREVO_API_KEY="synthetic-key",
                                                            DEFAULT_FROM_EMAIL="sender@example.org")
        self.assertEqual(values["EMAIL_BACKEND"], BACKEND)
        fixture = test_production_preflight.ProductionPreflightTests()
        for key, blocked in (("synthetic-key", False), ("", True)):
            with fixture.production(EMAIL_BACKEND=BACKEND, BREVO_API_KEY=key):
                output = fixture.run_scan(blocked=blocked)
            self.assertNotIn("synthetic-key", output)
            if blocked: self.assertIn("ERROR [email]", output)
            else: self.assertNotIn("ERROR [email]", output)

    def test_render_brevo_does_not_require_or_use_smtp_credentials(self):
        import deploy
        import os
        env = {**test_render_configuration.RenderConfigurationTests().environment(),
               "EMAIL_BACKEND": BACKEND, "BREVO_API_KEY": "synthetic-key"}
        for name in ("EMAIL_HOST", "EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD"):
            env.pop(name, None)
        with patch.dict(os.environ, env, clear=True):
            deploy.render_environment_check()
            os.environ.pop("BREVO_API_KEY")
            with self.assertRaises(RuntimeError): deploy.render_environment_check()


@override_settings(EMAIL_BACKEND=BACKEND, BREVO_API_KEY="synthetic-key", EMAIL_TIMEOUT=10,
                   DEFAULT_FROM_EMAIL="SkillSwap <sender@example.org>")
class BrevoWorkflowTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from accounts.models import EmailVerification
        self.user = get_user_model().objects.create_user("brevo_fixture", email="fixture@example.org",
            password="Disposable-Only-Password!78", is_active=False)
        self.state = EmailVerification.objects.create(user=self.user, email=self.user.email, legacy_access=False)

    def test_verification_welcome_and_recovery_keep_existing_html_plain_and_recipients(self):
        import re
        from accounts.email_services import send_code, verify_code
        from accounts.forms import RecoveryForm
        opener = BrevoTests().transport()
        with patch("core.brevo.build_opener", return_value=opener):
            self.assertTrue(send_code(self.user.pk))
            payload = json.loads(opener.open.call_args.args[0].data)
            code = re.search(r"\b\d{6}\b", payload["textContent"]).group()
            self.assertTrue(verify_code(self.user.email, code))
            form = RecoveryForm({"email": self.user.email})
            self.assertTrue(form.is_valid())
            form.save(domain_override="app.example.invalid", use_https=True,
                      from_email="sender@example.org", email_template_name="accounts/email/password_reset.txt")
        payloads = [json.loads(call.args[0].data) for call in opener.open.call_args_list]
        self.assertEqual([p["subject"] for p in payloads],
                         ["Verify your SkillSwap email", "Welcome to SkillSwap", "Reset your SkillSwap password"])
        for item in payloads:
            self.assertEqual(item["to"], [{"email": self.user.email}])
            self.assertTrue(item["textContent"])
            self.assertIn("SkillSwap", item["htmlContent"])
        self.assertIn("https://app.example.invalid/", payloads[-1]["htmlContent"])
        self.state.refresh_from_db()
        self.assertTrue(self.state.verified_at)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_active)

    def test_failed_https_verification_submission_preserves_existing_rollback_rules(self):
        from accounts.email_services import send_code, EmailDeliveryError
        opener = BrevoTests().transport()
        opener.open.side_effect = TimeoutError("synthetic-private-token")
        with patch("core.brevo.build_opener", return_value=opener), self.assertRaises(EmailDeliveryError):
            send_code(self.user.pk)
        self.state.refresh_from_db()
        self.user.refresh_from_db()
        self.assertFalse(self.state.code_digest)
        self.assertFalse(self.state.sent_at)
        self.assertEqual(self.state.send_count, 0)
        self.assertFalse(self.user.is_active)
