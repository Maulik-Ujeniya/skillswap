"""M30 presentation checks; disposable PostgreSQL records and locmem delivery only."""
import re
from datetime import timedelta
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape, strip_tags

from accounts.account_services import notify_previous_address, send_challenge
from accounts.email_services import send_code, send_template, verify_code
from accounts.models import EmailVerification
from barters.models import BarterSession
from barters.services import create_barter_request, send_barter_message, transition_barter_request
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from credits.models import CreditTransaction
from credits.services import confirm_completion
from credits.tests import CreditFixtures
from notifications.email_services import EVENTS, _context, activity_email_context
from notifications.test_email import verify
from .emailing import attach_email_html

User = get_user_model()
MAIL = {"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
        "PUBLIC_BASE_URL": "https://skillswap.example"}
PASSWORD = "Synthetic-Only-Account!84"


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.targets.append(dict(attrs).get("href", ""))


class MultipartAssertions:
    def html(self, message):
        self.assertEqual(message.content_subtype, "plain")
        self.assertTrue(message.body.strip())
        self.assertEqual(len(message.alternatives), 1)
        self.assertEqual(message.alternatives[0].mimetype, "text/html")
        self.assertEqual(message.message().get_content_type(), "multipart/alternative")
        self.assertEqual(message.attachments, [])
        content = message.alternatives[0].content
        self.assertIn('<html lang="en"', content)
        self.assertIn('role="presentation"', content)
        self.assertIn('max-width:600px', content)
        self.assertNotIn("<script", content)
        self.assertNotIn("<img", content)  # No trackers or image-dependent content.
        self.assertNotIn("<iframe", content)
        self.assertNotIn("@import", content)
        self.assertNotIn("<link", content)
        links = Links()
        links.feed(content)
        self.assertTrue(links.targets)
        for target in links.targets:
            self.assertEqual(urlsplit(target).netloc, "skillswap.example", target)
            self.assertEqual(urlsplit(target).scheme, "https", target)
        return content


@override_settings(**MAIL)
class AccountBrandedEmailTests(MultipartAssertions, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="ravi", email="ravi@example.invalid",
                                            first_name="Ravi", last_name="Shah", password=PASSWORD)
        self.state = EmailVerification.objects.create(user=self.user, email=self.user.email, legacy_access=False)

    def test_verification_is_personalized_multipart_and_shows_same_code_and_expiry(self):
        self.assertTrue(send_code(self.user.pk))
        message = mail.outbox[0]
        content = self.html(message)
        code = re.search(r"(?m)^[0-9]{6}$", message.body).group()
        self.assertEqual(message.subject, "Verify your SkillSwap email")
        self.assertEqual(message.to, [self.user.email])
        self.assertIn("Hello Ravi Shah,", content)
        self.assertIn("Hello Ravi Shah,", message.body)
        self.assertEqual(content.count(code), 1)
        self.assertNotIn(code, content.split('<table role="presentation"')[0])
        self.assertIn("10 minutes", content)
        self.assertIn("five attempts", content)
        self.assertIn("https://skillswap.example/verify-email/", content)
        self.assertNotIn(PASSWORD, content + message.body)

    def test_welcome_uses_real_award_and_dashboard_link_without_duplicate_sends(self):
        send_code(self.user.pk)
        code = re.search(r"(?m)^[0-9]{6}$", mail.outbox[0].body).group()
        mail.outbox.clear()
        self.assertTrue(verify_code(self.user.email, code))
        self.assertFalse(verify_code(self.user.email, code))
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        content = self.html(message)
        self.assertEqual(message.subject, "Welcome to SkillSwap")
        self.assertIn("Hello Ravi Shah,", content)
        award = CreditTransaction.objects.get(wallet__user=self.user, kind="welcome")
        self.assertIn(f"{award.amount} time credits", content)
        self.assertIn("not a live wallet balance", content)
        self.assertIn("https://skillswap.example/dashboard/", content)
        self.assertIn("https://skillswap.example/dashboard/", message.body)
        self.assertEqual(CreditTransaction.objects.filter(wallet__user=self.user, kind="welcome").count(), 1)

    def test_missing_welcome_ledger_does_not_invent_an_award(self):
        # Simulate missing optional presentation evidence in disposable records.
        CreditTransaction.objects.filter(wallet__user=self.user, kind="welcome").delete()
        send_template("welcome", self.user.email, {"user": self.user, "login_url": "https://skillswap.example/login/"})
        content = self.html(mail.outbox[0])
        self.assertNotIn("5 time credits", content + mail.outbox[0].body)

    def test_google_shaped_name_uses_existing_friendly_identity(self):
        self.user.username = "member_0123456789abcdef0123"
        self.user.first_name, self.user.last_name = "Jia", "Rao"
        self.user.set_unusable_password()
        self.user.save()
        send_template("welcome", self.user.email, {"user": self.user, "login_url": "https://skillswap.example/login/"})
        content = self.html(mail.outbox[0])
        self.assertIn("Hello Jia Rao,", content)
        self.assertNotIn(self.user.username, content)
        self.assertNotIn(self.user.email, content)

    def test_all_security_code_purposes_keep_context_recipient_and_ownership_instructions(self):
        cases = [("account-email", "new@example.invalid", "/account/email/", "current email remains active"),
                 ("verify-current", self.user.email, "/account/email/", "does not authorize a password change"),
                 ("password-otp", self.user.email, "/account/password/", "Authorize password settings")]
        for purpose, recipient, path, instruction in cases:
            with self.subTest(purpose=purpose):
                self.state.sent_at = None
                mail.outbox.clear()
                send_challenge(self.user, self.state, recipient, purpose)
                message = mail.outbox[0]
                content = self.html(message)
                self.assertEqual(message.to, [recipient])
                self.assertEqual(message.subject, "SkillSwap account security code")
                code = re.search(r"\b[0-9]{6}\b", message.body).group()
                self.assertIn(code, content)
                self.assertIn("10 minutes", content)
                self.assertIn(instruction, content)
                self.assertIn("https://skillswap.example" + path, content)
                self.assertNotIn(PASSWORD, message.body + content)

    def test_previous_address_notice_is_multipart_without_new_address_or_code(self):
        notify_previous_address("previous@example.invalid")
        message = mail.outbox[0]
        content = self.html(message)
        self.assertEqual(message.to, ["previous@example.invalid"])
        self.assertEqual(message.subject, "SkillSwap account email changed")
        self.assertNotIn(self.user.email, content + message.body)
        visible = strip_tags(re.sub(r"<style.*?</style>", "", content, flags=re.S))
        self.assertNotRegex(visible + message.body, r"\b[0-9]{6}\b")
        self.assertIn("https://skillswap.example/password-reset/", content)

    def test_password_reset_has_same_trusted_one_time_link_in_both_parts(self):
        self.state.verified_at = timezone.now()
        self.state.save()
        response = self.client.post(reverse("accounts:password_reset"), {"email": self.user.email})
        self.assertEqual(response.status_code, 302)
        message = mail.outbox[0]
        content = self.html(message)
        link = re.search(r"https://skillswap.example/password-reset/\S+", message.body).group()
        self.assertEqual(message.subject, "Reset your SkillSwap password")
        self.assertIn('href="' + link + '"', content)
        self.assertIn("One hour", content)
        self.assertIn("stops working after your password changes", content.lower())
        self.assertNotIn(PASSWORD, content + message.body)


@override_settings(**MAIL)
class ActivityBrandedEmailTests(MultipartAssertions, CreditFixtures, TestCase):
    def setUp(self):
        self.sender.first_name, self.sender.last_name = "Ravi", "Shah"
        self.sender.save()
        self.recipient.first_name, self.recipient.last_name = "Anaya", "Rao"
        self.recipient.save()
        verify(self.sender)
        verify(self.recipient)

    def event(self, action, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return action(**kwargs)

    def test_new_request_is_personalized_but_private_note_is_not_exposed(self):
        barter = self.event(create_barter_request, sender=self.sender, requested_skill=self.requested,
                            message="PRIVATE-BARTER-NOTE")
        message = mail.outbox[0]
        content = self.html(message)
        self.assertEqual(message.to, [self.recipient.email])
        self.assertEqual(message.subject, "SkillSwap: New barter request")
        self.assertIn("Hello Anaya Rao,", content)
        self.assertIn(self.requested.title, content)
        self.assertIn("Pending", content)
        self.assertIn(f"https://skillswap.example/barters/#barter-{barter.pk}", content)
        self.assertNotIn("PRIVATE-BARTER-NOTE", content + message.body)

    def test_accepted_rejected_and_cancelled_statuses_have_correct_subjects_and_targets(self):
        for status in ("accepted", "rejected", "cancelled"):
            with self.subTest(status=status):
                mail.outbox.clear()
                barter = self.make_request()
                actor = self.sender if status == "cancelled" else self.recipient
                recipient = self.recipient if status == "cancelled" else self.sender
                self.event(transition_barter_request, request_id=barter.pk, actor=actor, status=status)
                self.assertEqual(len(mail.outbox), 1)
                message = mail.outbox[0]
                content = self.html(message)
                self.assertEqual(message.to, [recipient.email])
                self.assertEqual(message.subject, "SkillSwap: Barter request " + status)
                self.assertIn(status.capitalize(), content)

    def test_chat_includes_workflow_link_but_neither_message_nor_request_body(self):
        self.event(send_barter_message, request_id=self.accepted.pk, sender=self.sender,
                   content="PRIVATE-CHAT-CONTENT")
        message = mail.outbox[0]
        content = self.html(message)
        self.assertEqual(message.subject, "SkillSwap: New chat message")
        self.assertIn(f"https://skillswap.example/barters/{self.accepted.pk}/chat/", content)
        self.assertNotIn("PRIVATE-CHAT-CONTENT", content + message.body)
        self.assertNotIn(self.accepted.message, content + message.body)

    def test_session_states_have_real_utc_times_roles_and_duration(self):
        for status in ("pending", "confirmed", "declined"):
            with self.subTest(status=status):
                mail.outbox.clear()
                session = self.event(propose_session, request_id=self.accepted.pk, proposer=self.sender,
                                     delivered_skill=self.requested, duration_hours=2, scheduled_for=future_time())
                if status != "pending":
                    mail.outbox.clear()
                    self.event(respond_to_session, session_id=session.pk, actor=self.recipient, status=status)
                message = mail.outbox[0]
                content = self.html(message)
                self.assertEqual(message.to, [self.recipient.email if status == "pending" else self.sender.email])
                self.assertEqual(message.subject, "SkillSwap: Session " + ("proposed" if status == "pending" else status))
                self.assertIn(session.scheduled_for.strftime("%d %b %Y at %H:%M UTC"), content)
                self.assertIn(session.ends_at.strftime("%d %b %Y at %H:%M UTC"), content)
                self.assertIn("2 hours", content)
                self.assertIn("Anaya Rao", content)
                self.assertIn("Ravi Shah", content)

    def test_settlement_uses_paired_ledger_for_recipient_specific_html_without_replay(self):
        session = self.ended(hours=2)
        self.event(confirm_completion, session_id=session.pk, actor=self.sender)
        self.assertEqual(mail.outbox, [])
        self.event(confirm_completion, session_id=session.pk, actor=self.recipient)
        self.assertEqual(len(mail.outbox), 2)
        for message in mail.outbox:
            content = self.html(message)
            kind = "spent" if message.to == [self.sender.email] else "earned"
            self.assertIn(f"You {kind} 2 time credits.", content)
            self.assertIn("Completed &amp; settled", content)
            self.assertIn("not your current wallet balance", content)
            self.assertIn("https://skillswap.example/wallet/#transaction-history", content)
        with self.assertRaises(ValidationError):
            self.event(confirm_completion, session_id=session.pk, actor=self.sender)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(session.credit_transactions.count(), 2)
        self.assert_balances(sender=3, recipient=7)

    def test_missing_legacy_terms_use_truthful_fallbacks_without_invented_roles(self):
        legacy = BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
                                             scheduled_for=future_time(), skill_title="")
        data = activity_email_context("session_proposed", _context(self.accepted, "/barters/", legacy))
        message = mail.EmailMultiAlternatives("Fixture", "Plain fixture", to=["fixture@example.invalid"])
        attach_email_html(message, "notifications/email/activity.html", data, user=self.sender)
        content = self.html(message)
        self.assertIn("Skill details unavailable", content)
        self.assertGreaterEqual(content.count("Not recorded"), 3)
        self.assertNotIn("You earned", content)

    def test_skill_and_name_html_are_escaped_while_plain_text_remains_readable(self):
        title = 'C++ <Studio> & "Practice"'
        self.requested.title = title
        self.requested.save()
        self.recipient.first_name, self.recipient.last_name = "", ""
        self.recipient.username = '<img src=x onerror="bad">'
        self.recipient.save()
        self.event(create_barter_request, sender=self.sender, requested_skill=self.requested, message="Private")
        message = mail.outbox[0]
        content = self.html(message)
        self.assertIn(str(escape(title)), content)
        self.assertIn(str(escape(self.recipient.username)), content)
        self.assertNotIn("<Studio>", content)
        self.assertNotIn("<img src=x", content)
        self.assertIn(title, message.body)

    def test_html_transport_failure_does_not_undo_settlement_or_expose_details(self):
        session = self.ended(hours=1)
        self.event(confirm_completion, session_id=session.pk, actor=self.sender)
        with patch("notifications.email_services.EmailMultiAlternatives.send", side_effect=RuntimeError("PRIVATE-TRANSPORT")), self.assertLogs("notifications.email_services", level="WARNING") as logs:
            self.event(confirm_completion, session_id=session.pk, actor=self.recipient)
        session.refresh_from_db()
        self.assertIsNotNone(session.settled_at)
        self.assertEqual(session.credit_transactions.count(), 2)
        self.assertNotIn("PRIVATE-TRANSPORT", " ".join(logs.output))
        self.assert_balances(sender=4, recipient=6)


@override_settings(**MAIL)
class EmailComponentTests(MultipartAssertions, SimpleTestCase):
    def test_all_activity_templates_have_safe_links_and_no_tracking_or_script_dependencies(self):
        for event, (title, intro) in EVENTS.items():
            with self.subTest(event=event):
                data = activity_email_context(event, {"introduction": intro, "skill_title": "Synthetic skill",
                    "action_url": "https://skillswap.example/barters/"})
                message = mail.EmailMultiAlternatives("SkillSwap: " + title, "Synthetic plain text")
                attach_email_html(message, "notifications/email/activity.html", data)
                content = self.html(message)
                self.assertIn("Synthetic skill", content)
                self.assertIn("View current status in SkillSwap", content)
                self.assertIn("prefers-reduced-motion", content)


@override_settings(**MAIL)
class EmailResponsivePresentationTests(SimpleTestCase):
    def render_email(self, template, **data):
        message = mail.EmailMultiAlternatives("Synthetic preview", "Plain fallback")
        attach_email_html(message, template, {"action_url": "https://skillswap.example/barters/", **data})
        return message.alternatives[0].content

    def test_security_email_has_mobile_layout_and_explicit_dark_component_colors(self):
        content = self.render_email("accounts/email/verification.html", code="012345", verify_url="https://skillswap.example/verify-email/")
        self.assertIn('class="email-highlight"', content)
        self.assertIn('class="email-code"', content)
        self.assertIn("012345", content)
        self.assertIn("@media screen and (max-width:620px)", content)
        self.assertIn("@media (prefers-color-scheme:dark)", content)
        self.assertIn(".email-footer { padding:19px 18px !important; }", content)
        self.assertIn(".email-highlight-value,.email-code { color:#f2f7e9 !important; }", content)
        self.assertIn('name="color-scheme" content="light only"', content)

    def test_cta_retains_inline_contrast_and_target_without_stylesheet(self):
        content = self.render_email("accounts/email/email_changed.html", recovery_url="https://skillswap.example/password-reset/")
        content = re.sub(r"<style\b[^>]*>.*?</style>", "", content, flags=re.S)
        self.assertIn('bgcolor="#d4f287"', content)
        self.assertIn("background-color:#d4f287;color:#103b2e", content)
        self.assertIn("padding:15px 22px", content)
        self.assertIn('href="https://skillswap.example/barters/"', content)
        self.assertIn("copy this link", content)

    def test_welcome_and_both_settlement_directions_share_highlight_and_status_components(self):
        cases = [("accounts/email/welcome.html", {"welcome_credits": 5, "dashboard_url": "https://skillswap.example/dashboard/"})]
        for kind in ("earned", "spent"):
            cases.append(("notifications/email/activity.html", {"credit_kind": kind, "credits": 2, "status_tone": "positive", "status_label": "Completed & settled"}))
        for template, data in cases:
            with self.subTest(template=template, kind=data.get("credit_kind")):
                content = self.render_email(template, **data)
                for name in ("email-highlight", "email-highlight-title", "email-highlight-value", "email-highlight-copy", "email-status-positive"):
                    self.assertRegex(content, r'class="[^"]*\b' + name + r'\b')


    def test_phone_header_and_action_have_neutral_and_peach_fallbacks_without_client_hacks(self):
        content = self.render_email("accounts/email/verification.html", code="012345", verify_url="https://skillswap.example/verify-email/")
        self.assertIn('bgcolor="#103b2e" class="email-header"', content)
        self.assertIn('class="email-wordmark"', content)
        self.assertIn('class="email-button-cell"', content)
        self.assertIn(".email-header,.email-head { background-color:#f1f2e9 !important; background-image:none !important; }", content)
        self.assertIn(".email-button-cell,.email-button { background-color:#f0c6a8 !important;", content)
        self.assertIn(":root { color-scheme:light dark;", content)
        self.assertNotIn("mix-blend-mode", content)
        self.assertNotIn("-webkit-text-fill-color", content)
        self.assertNotIn("<img", content)

    def test_long_synthetic_content_is_escaped_with_breakable_summary_values(self):
        title = "Photography-" * 25 + "<private>"
        content = self.render_email("notifications/email/activity.html", recipient_name="SyntheticMember" * 12,
                                   summary_rows=[("Skill", title)], status_label="Pending", status_tone="neutral")
        self.assertIn("&lt;private&gt;", content)
        self.assertNotIn("<private>", content)
        self.assertIn('class="email-copy email-summary-value"', content)
        self.assertIn("word-break:break-word;overflow-wrap:anywhere", content)
        self.assertIn(".email-summary-value { padding:9px 10px !important;", content)
