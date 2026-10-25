"""Transactional mail tests: isolated PostgreSQL fixtures and locmem only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import EmailVerification
from barters.models import BarterMessage, BarterRequest, BarterSession
from barters.services import create_barter_request, send_barter_message, transition_barter_request
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from barters.tests import make_skill
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures
from .email_services import eligible_email
from .models import Notification
from .services import notify_participant

User = get_user_model()
MAIL_SETTINGS = {"EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
                 "PUBLIC_BASE_URL": "https://skillswap.example"}


def verify(user):
    EmailVerification.objects.update_or_create(user=user, defaults={
        "email": user.email, "verified_at": timezone.now(), "legacy_access": False,
    })


@override_settings(**MAIL_SETTINGS)
class ActivityEmailTests(CreditFixtures, TestCase):
    def setUp(self):
        verify(self.sender)
        verify(self.recipient)
        Notification.objects.all().delete()

    def run_event(self, action, **kwargs):
        with self.captureOnCommitCallbacks(execute=True):
            return action(**kwargs)

    def chat(self, sender=None, content="Private conversation not for email"):
        return self.run_event(send_barter_message, request_id=self.accepted.pk,
                              sender=sender or self.sender, content=content)

    def proposal(self, proposer=None):
        return propose_session(request_id=self.accepted.pk, proposer=proposer or self.sender,
                               scheduled_for=future_time(), delivered_skill=self.requested, duration_hours=2)

    def assert_mail(self, recipient, subject):
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [recipient.email])
        self.assertEqual(message.subject, "SkillSwap: " + subject)
        self.assertEqual(message.content_subtype, "plain")
        self.assertIn("The SkillSwap team", message.body)
        return message

    def test_new_request_emails_only_verified_recipient_and_uses_trusted_link(self):
        barter = self.run_event(create_barter_request, sender=self.sender, requested_skill=self.requested,
                                message="Private barter message excluded")
        message = self.assert_mail(self.recipient, "New barter request")
        self.assertIn(self.requested.title, message.body)
        self.assertIn(f"https://skillswap.example/barters/#barter-{barter.pk}", message.body)
        self.assertNotIn("Private barter message excluded", message.body)
        self.assertEqual(Notification.objects.count(), 1)

    def test_accept_and_reject_email_only_original_sender(self):
        for status in ("accepted", "rejected"):
            with self.subTest(status=status):
                mail.outbox.clear()
                barter = self.make_request()
                self.run_event(transition_barter_request, request_id=barter.pk, actor=self.recipient, status=status)
                self.assert_mail(self.sender, "Barter request " + status)

    def test_cancel_emails_recipient_without_adding_an_inapp_event(self):
        barter = self.make_request()
        self.run_event(transition_barter_request, request_id=barter.pk, actor=self.sender, status="cancelled")
        self.assert_mail(self.recipient, "Barter request cancelled")
        self.assertEqual(Notification.objects.count(), 0)
        barter.refresh_from_db()
        self.assertEqual(barter.status, "cancelled")

    def test_chat_both_directions_are_private_and_never_email_the_sender(self):
        for actor, recipient in ((self.sender, self.recipient), (self.recipient, self.sender)):
            with self.subTest(actor=actor.pk):
                mail.outbox.clear()
                self.chat(sender=actor, content="Confidential chat body 12345")
                message = self.assert_mail(recipient, "New chat message")
                self.assertNotIn("Confidential chat body 12345", message.body)
                self.assertIn(f"https://skillswap.example/barters/{self.accepted.pk}/chat/", message.body)

    def test_session_proposal_emails_other_participant(self):
        session = self.run_event(self.proposal)
        message = self.assert_mail(self.recipient, "Session proposed")
        self.assertIn("UTC", message.body)
        self.assertIn("Duration: 2 hours", message.body)
        self.assertIn(f"#session-{session.pk}", message.body)

    def test_session_confirmation_and_decline_email_proposer(self):
        for status in ("confirmed", "declined"):
            with self.subTest(status=status):
                mail.outbox.clear()
                proposal = self.proposal(proposer=self.recipient)
                self.run_event(respond_to_session, session_id=proposal.pk, actor=self.sender, status=status)
                self.assert_mail(self.recipient, "Session " + status)

    def test_one_completion_confirmation_sends_nothing(self):
        proposal = self.ended(hours=2)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.sender)
        self.assertEqual(mail.outbox, [])
        self.assert_balances()

    def test_settlement_emails_both_with_actual_earned_and_spent_ledger_amounts(self):
        proposal = self.ended(hours=2)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.sender)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.recipient)
        self.assertEqual(len(mail.outbox), 2)
        messages = {message.to[0]: message for message in mail.outbox}
        self.assertIn("You spent 2 time credits.", messages[self.sender.email].body)
        self.assertIn("You earned 2 time credits.", messages[self.recipient.email].body)
        for message in messages.values():
            self.assertIn("https://skillswap.example/wallet/#transaction-history", message.body)
            self.assertIn("not your current wallet balance", message.body)
        self.assertEqual(Notification.objects.filter(event_type="session_settled").count(), 1)
        self.assert_balances(sender=3, recipient=7)

    def test_offered_skill_settlement_does_not_assume_requester_is_learner(self):
        proposal = self.ended(skill=self.offered, hours=3)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.recipient)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.sender)
        messages = {message.to[0]: message for message in mail.outbox}
        self.assertEqual(len(messages), 2)
        self.assertIn("You earned 3 time credits.", messages[self.sender.email].body)
        self.assertIn("You spent 3 time credits.", messages[self.recipient.email].body)
        self.assert_balances(sender=8, recipient=2)

    def test_unverified_legacy_missing_state_and_inactive_users_are_not_emailed(self):
        state = EmailVerification.objects.get(user=self.recipient)
        for mode in ("unverified", "legacy", "missing", "inactive", "changed_email"):
            with self.subTest(mode=mode):
                verify(self.recipient)
                User.objects.filter(pk=self.recipient.pk).update(is_active=True)
                if mode in {"unverified", "legacy"}:
                    EmailVerification.objects.filter(user=self.recipient).update(verified_at=None, legacy_access=mode == "legacy")
                elif mode == "missing":
                    EmailVerification.objects.filter(user=self.recipient).delete()
                elif mode == "inactive":
                    User.objects.filter(pk=self.recipient.pk).update(is_active=False)
                else:
                    EmailVerification.objects.filter(user=self.recipient).update(email="different@example.com")
                self.chat()
                self.assertEqual(mail.outbox, [])

    def test_empty_invalid_and_ambiguous_email_addresses_are_not_emailed(self):
        for address in ("", "invalid-address", self.sender.email.upper()):
            with self.subTest(address=address):
                User.objects.filter(pk=self.recipient.pk).update(email=address)
                EmailVerification.objects.filter(user=self.recipient).update(email=address)
                self.chat()
                self.assertEqual(mail.outbox, [])

    def test_google_verified_m26_record_is_eligible_without_a_password(self):
        self.recipient.set_unusable_password()
        self.recipient.save(update_fields=["password"])
        self.chat()
        self.assert_mail(self.recipient, "New chat message")

    def test_grandfathered_access_alone_is_not_verification(self):
        EmailVerification.objects.filter(user=self.recipient).update(legacy_access=True, verified_at=None)
        self.chat()
        self.assertEqual(mail.outbox, [])
        self.assertTrue(Notification.objects.filter(recipient=self.recipient).exists())

    def test_verified_email_matching_is_case_insensitive(self):
        EmailVerification.objects.filter(user=self.recipient).update(email=self.recipient.email.upper())
        self.chat()
        self.assert_mail(self.recipient, "New chat message")

    def test_delivery_rechecks_current_verification_after_event_creation(self):
        with self.captureOnCommitCallbacks(execute=True):
            send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Safe notification")
            EmailVerification.objects.filter(user=self.recipient).update(verified_at=None)
        self.assertEqual(mail.outbox, [])

    def test_duplicate_event_processing_and_read_requests_do_not_resend(self):
        message = self.chat()
        self.client.force_login(self.recipient)
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(2):
                notify_participant(actor=self.sender, barter=self.accepted, event_type="chat_message", event_id=message.pk)
                self.client.get(reverse("notifications:inbox"))
                self.client.get(reverse("barters:chat", args=[self.accepted.pk]))
                self.recipient.save()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_repeated_cancellation_and_completion_cannot_resend(self):
        barter = self.make_request()
        self.run_event(transition_barter_request, request_id=barter.pk, actor=self.sender, status="cancelled")
        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(ValidationError):
            transition_barter_request(request_id=barter.pk, actor=self.sender, status="cancelled")
        self.assertEqual(len(mail.outbox), 1)
        mail.outbox.clear()
        proposal = self.ended(hours=1)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.sender)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.recipient)
        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assertEqual(len(mail.outbox), 2)

    def test_rollback_discards_notification_and_cancellation_callbacks(self):
        barter = self.make_request()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with self.assertRaises(RuntimeError), transaction.atomic():
                send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Rollback")
                transition_barter_request(request_id=barter.pk, actor=self.sender, status="cancelled")
                raise RuntimeError("Rollback fixture")
        self.assertEqual(callbacks, [])
        self.assertEqual(mail.outbox, [])
        self.assertEqual(BarterMessage.objects.count(), 0)
        barter.refresh_from_db()
        self.assertEqual(barter.status, "pending")

    def test_smtp_failure_is_sanitized_and_does_not_undo_request(self):
        secret = "SMTP exception includes a fake password and token which must not be logged"
        with patch("notifications.email_services.EmailMultiAlternatives.send", side_effect=RuntimeError(secret)), self.assertLogs("notifications.email_services", level="WARNING") as logs:
            barter = self.run_event(create_barter_request, sender=self.sender, requested_skill=self.requested, message="Persist this")
        self.assertTrue(BarterRequest.objects.filter(pk=barter.pk).exists())
        self.assertTrue(Notification.objects.filter(barter=barter).exists())
        self.assertNotIn(secret, " ".join(logs.output))
        self.assertNotIn(self.recipient.email, " ".join(logs.output))

    def test_zero_send_result_preserves_chat_and_records_safe_warning(self):
        with patch("notifications.email_services.EmailMultiAlternatives.send", return_value=0), self.assertLogs("notifications.email_services", level="WARNING"):
            message = self.chat()
        self.assertTrue(BarterMessage.objects.filter(pk=message.pk).exists())

    def test_smtp_failure_does_not_undo_cancellation_or_session_response(self):
        barter = self.make_request()
        proposal = self.proposal()
        with patch("notifications.email_services.EmailMultiAlternatives.send", side_effect=RuntimeError("smtp unavailable")), self.assertLogs("notifications.email_services", level="WARNING"):
            self.run_event(transition_barter_request, request_id=barter.pk, actor=self.sender, status="cancelled")
            self.run_event(respond_to_session, session_id=proposal.pk, actor=self.recipient, status="confirmed")
        barter.refresh_from_db()
        proposal.refresh_from_db()
        self.assertEqual((barter.status, proposal.status), ("cancelled", "confirmed"))

    def test_smtp_failure_cannot_undo_settlement_or_block_second_recipient(self):
        proposal = self.ended(hours=2)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.sender)
        with patch("notifications.email_services.EmailMultiAlternatives.send", side_effect=[RuntimeError("smtp failure"), 1]) as send, self.assertLogs("notifications.email_services", level="WARNING"):
            self.run_event(confirm_completion, session_id=proposal.pk, actor=self.recipient)
        self.assertEqual(send.call_count, 2)
        proposal.refresh_from_db()
        self.assertIsNotNone(proposal.settled_at)
        self.assertEqual(proposal.credit_transactions.count(), 2)
        self.assert_balances(sender=3, recipient=7)

    def test_insufficient_credits_create_no_settlement_email(self):
        proposal = self.ended(hours=6)
        self.run_event(confirm_completion, session_id=proposal.pk, actor=self.recipient)
        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assertEqual(mail.outbox, [])
        self.assert_balances()

    def test_unauthorized_or_invalid_actions_create_no_email(self):
        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(PermissionDenied):
                send_barter_message(request_id=self.accepted.pk, sender=self.stranger, content="Unauthorized")
            with self.assertRaises(ValidationError):
                send_barter_message(request_id=self.accepted.pk, sender=self.sender, content=" ")
            with self.assertRaises(PermissionDenied):
                transition_barter_request(request_id=self.accepted.pk, actor=self.stranger, status="cancelled")
        self.assertEqual(mail.outbox, [])

    def test_deleted_record_and_unsafe_notification_destination_skip_email(self):
        with self.captureOnCommitCallbacks(execute=True):
            message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Privacy")
            Notification.objects.filter(event_key=f"chat_message:{message.pk}").update(destination="https://evil.example/")
        self.assertEqual(mail.outbox, [])
        with self.captureOnCommitCallbacks(execute=True):
            message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Gone")
            Notification.objects.filter(event_key=f"chat_message:{message.pk}").delete()
        self.assertEqual(mail.outbox, [])

    def test_unsettled_session_notification_cannot_claim_a_transfer(self):
        proposal = self.proposal()
        with self.captureOnCommitCallbacks(execute=True):
            notify_participant(actor=self.sender, barter=self.accepted, session=proposal,
                               event_type="session_settled", event_id=proposal.pk)
        self.assertEqual(mail.outbox, [])


@override_settings(**MAIL_SETTINGS)
class TimedSettlementEmailTests(CreditFixtures, TestCase):
    """Advance only the test clock; leave the agreed session terms untouched."""

    def setUp(self):
        verify(self.sender)
        verify(self.recipient)

    def confirmed_session(self, skill, hours=2):
        proposal = propose_session(
            request_id=self.accepted.pk, proposer=self.sender,
            scheduled_for=future_time(), delivered_skill=skill, duration_hours=hours,
        )
        return respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")

    def complete(self, proposal, actor):
        with self.captureOnCommitCallbacks(execute=True):
            return confirm_completion(session_id=proposal.pk, actor=actor)

    def assert_settlement(self, proposal, last_actor):
        proposal.refresh_from_db()
        self.assertIsNotNone(proposal.provider_completed_at)
        self.assertIsNotNone(proposal.learner_completed_at)
        self.assertIsNotNone(proposal.settled_at)
        self.assertEqual(proposal.status, "confirmed")
        self.assertEqual(set(proposal.credit_transactions.values_list(
            "wallet__user_id", "kind", "amount",
        )), {(proposal.provider_id, "earned", proposal.duration_hours),
             (proposal.learner_id, "spent", -proposal.duration_hours)})
        self.assertEqual(proposal.credit_transactions.count(), 2)
        for actor, amount in ((proposal.provider, proposal.duration_hours),
                              (proposal.learner, -proposal.duration_hours)):
            wallet = Wallet.objects.get(user=actor)
            self.assertEqual(wallet.balance, 5 + amount)
            self.assertEqual(wallet.balance, sum(wallet.transactions.values_list("amount", flat=True)))
        event = Notification.objects.get(session=proposal, event_type="session_settled")
        other_id = proposal.learner_id if last_actor.pk == proposal.provider_id else proposal.provider_id
        self.assertEqual(event.recipient_id, other_id)
        self.assertEqual(event.barter_id, self.accepted.pk)
        self.assertEqual(event.event_key, f"session_settled:{proposal.pk}")
        self.assertEqual(event.destination, reverse("barters:sessions", args=[self.accepted.pk]) + f"#session-{proposal.pk}")

    def assert_settlement_emails(self, proposal):
        self.assertEqual(len(mail.outbox), 2)
        messages = {message.to[0]: message for message in mail.outbox}
        self.assertEqual(set(messages), {proposal.provider.email, proposal.learner.email})
        for actor, kind in ((proposal.provider, "earned"), (proposal.learner, "spent")):
            message = messages[actor.email]
            self.assertEqual(message.to, [actor.email])
            self.assertEqual(message.subject, "SkillSwap: Session completed and credits settled")
            self.assertIn(f"Skill: {proposal.skill_title}", message.body)
            self.assertIn(f"Duration: {proposal.duration_hours} hours", message.body)
            self.assertIn(f"You {kind} {proposal.duration_hours} time credits.", message.body)
            self.assertIn(proposal.scheduled_for.strftime("%d %b %Y at %H:%M UTC"), message.body)
            self.assertIn(f"https://skillswap.example/barters/{self.accepted.pk}/sessions/#session-{proposal.pk}", message.body)
            self.assertIn("https://skillswap.example/wallet/#transaction-history", message.body)

    def test_mocked_clock_blocks_early_completion_then_provider_first_settles_once(self):
        proposal = self.confirmed_session(self.requested, hours=2)
        scheduled_for = proposal.scheduled_for
        with patch("credits.services.timezone.now", return_value=proposal.ends_at - timedelta(microseconds=1)):
            for actor in (proposal.provider, proposal.learner):
                with self.assertRaisesMessage(ValidationError, "scheduled session end time"):
                    self.complete(proposal, actor)
        proposal.refresh_from_db()
        self.assertIsNone(proposal.provider_completed_at)
        self.assertIsNone(proposal.learner_completed_at)
        self.assertFalse(proposal.credit_transactions.exists())
        self.assertFalse(Notification.objects.filter(session=proposal, event_type="session_settled").exists())
        self.assertEqual(mail.outbox, [])
        self.assert_balances()
        after_end = proposal.ends_at + timedelta(seconds=1)
        with patch("credits.services.timezone.now", return_value=after_end):
            first = self.complete(proposal, proposal.provider)
            self.assertEqual(first.provider_completed_at, after_end)
            self.assertIsNone(first.learner_completed_at)
            self.assertIsNone(first.settled_at)
            self.assertFalse(first.credit_transactions.exists())
            self.assertEqual(mail.outbox, [])
            self.assert_balances()
            with self.assertRaises(ValidationError):
                self.complete(proposal, proposal.provider)
            self.complete(proposal, proposal.learner)
            self.assert_settlement(proposal, proposal.learner)
            self.assert_settlement_emails(proposal)
            for actor in (proposal.provider, proposal.learner):
                with self.assertRaises(ValidationError):
                    self.complete(proposal, actor)
            self.assert_settlement(proposal, proposal.learner)
            self.assertEqual(len(mail.outbox), 2)
        proposal.refresh_from_db()
        self.assertEqual(proposal.scheduled_for, scheduled_for)

    def test_mocked_clock_allows_learner_first_and_settles_offered_skill(self):
        proposal = self.confirmed_session(self.offered, hours=3)
        with patch("credits.services.timezone.now", return_value=proposal.ends_at + timedelta(seconds=1)):
            first = self.complete(proposal, proposal.learner)
            self.assertIsNotNone(first.learner_completed_at)
            self.assertIsNone(first.provider_completed_at)
            self.assertIsNone(first.settled_at)
            self.assertFalse(first.credit_transactions.exists())
            self.assert_balances()
            self.assertEqual(mail.outbox, [])
            self.complete(proposal, proposal.provider)
        self.assert_settlement(proposal, proposal.provider)
        self.assert_settlement_emails(proposal)

    def test_mocked_clock_settlement_survives_both_smtp_failures_without_replay(self):
        proposal = self.confirmed_session(self.requested)
        with patch("credits.services.timezone.now", return_value=proposal.ends_at + timedelta(seconds=1)):
            self.complete(proposal, proposal.provider)
            with patch("notifications.email_services.EmailMultiAlternatives.send", side_effect=RuntimeError("transport unavailable")) as send, self.assertLogs("notifications.email_services", level="WARNING"):
                self.complete(proposal, proposal.learner)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(mail.outbox, [])
            self.assert_settlement(proposal, proposal.learner)
            for actor in (proposal.provider, proposal.learner):
                with self.assertRaises(ValidationError):
                    self.complete(proposal, actor)
            self.assert_settlement(proposal, proposal.learner)


@override_settings(**MAIL_SETTINGS)
class CommitAndConcurrencyEmailTests(TransactionTestCase):
    def setUp(self):
        self.sender = User.objects.create_user(username="commit_sender", email="commit.sender@example.com")
        self.recipient = User.objects.create_user(username="commit_recipient", email="commit.recipient@example.com")
        verify(self.sender)
        verify(self.recipient)
        self.skill = make_skill(self.recipient)

    def test_real_outer_commit_sends_only_after_atomic_block_finishes(self):
        with transaction.atomic():
            create_barter_request(sender=self.sender, requested_skill=self.skill, message="Commit fixture")
            self.assertEqual(mail.outbox, [])
        self.assertEqual(len(mail.outbox), 1)

    def test_real_outer_rollback_never_sends_or_saves_activity(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            create_barter_request(sender=self.sender, requested_skill=self.skill, message="Rollback fixture")
            raise RuntimeError("Rollback")
        self.assertEqual(mail.outbox, [])
        self.assertEqual(BarterRequest.objects.count(), 0)
        self.assertEqual(Notification.objects.count(), 0)

    def test_concurrent_duplicate_notification_creation_emails_once(self):
        barter = BarterRequest.objects.create(sender=self.sender, recipient=self.recipient,
                                              requested_skill=self.skill, message="Fixture", status="accepted")
        message = BarterMessage.objects.create(barter_request=barter, sender=self.sender, content="Private")
        barrier = Barrier(2)

        def notify(_):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                return notify_participant(actor=self.sender, barter=barter, event_type="chat_message", event_id=message.pk).pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            ids = list(executor.map(notify, range(2)))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
