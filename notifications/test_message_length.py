"""Notification formatting must not roll back valid participant workflows."""
import unicodedata
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.identity import friendly_name
from accounts.models import EmailVerification
from accounts.profile_forms import ProfileForm
from barters.models import BarterRequest
from barters.services import create_barter_request, send_barter_message, transition_barter_request
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from .models import Notification
from .services import notify_participant
from .tests import NotificationFixtures


DESCRIPTIONS = {
    "barter_received": "sent you a barter request",
    "barter_accepted": "accepted your barter request",
    "barter_rejected": "rejected your barter request",
    "chat_message": "sent you a chat message",
    "session_proposed": "proposed a session",
    "session_confirmed": "confirmed your session proposal",
    "session_declined": "declined your session proposal",
    "session_settled": "confirmed completion; the session is complete and its credits have transferred",
}


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class NotificationMessageLengthTests(NotificationFixtures, TestCase):
    def names(self, user, first="A" * 150, last="B" * 150):
        form = ProfileForm(data={"first_name": first, "last_name": last}, instance=user.profile)
        self.assertTrue(form.is_valid(), form.errors)
        user.first_name = form.cleaned_data["first_name"]
        user.last_name = form.cleaned_data["last_name"]
        user.save(update_fields=["first_name", "last_name"])

    def both_long(self):
        self.names(self.sender)
        self.names(self.recipient, "C" * 150, "D" * 150)

    def finance(self):
        return (list(Wallet.objects.order_by("pk").values()),
                list(CreditTransaction.objects.order_by("pk").values()))

    def assert_notice(self, item, actor, recipient, event):
        limit = Notification._meta.get_field("message").max_length
        suffix = f" {DESCRIPTIONS[event]}."
        self.assertEqual((item.recipient_id, item.event_type), (recipient.pk, event))
        self.assertLessEqual(len(item.message), limit)
        self.assertTrue(item.message.endswith(suffix))
        self.assertTrue(item.destination_available)
        self.assertEqual(item.destination, item.expected_destination())
        self.assertEqual(item.message.encode("utf-8").decode("utf-8"), item.message)
        full = friendly_name(actor)
        if len(full + suffix) <= limit:
            self.assertEqual(item.message, full + suffix)
        else:
            name = item.message[:-len(suffix)]
            self.assertTrue(name.endswith("…"))
            prefix = name[:-1]
            self.assertTrue(full.startswith(prefix))
            self.assertNotEqual(unicodedata.category(full[len(prefix)])[0], "M")

    def test_maximum_valid_profile_names_allow_request_creation_without_rollback(self):
        self.client.force_login(self.sender)
        response = self.client.post(reverse("accounts:profile_edit"), {
            "first_name": "A" * 150, "last_name": "B" * 150,
        })
        self.assertEqual(response.status_code, 302)
        self.sender.refresh_from_db()
        self.assertEqual((len(self.sender.first_name), len(self.sender.last_name)), (150, 150))
        before = self.finance()
        count = BarterRequest.objects.count()
        response = self.client.post(reverse("barters:create", args=[self.requested.pk]), {
            "message": "Private synthetic request", "offered_skill": self.offered.pk,
        })
        self.assertEqual(response.status_code, 302, {
            "errors": response.context["form"].errors if response.status_code == 200 else None,
            "requests_before": count, "requests_after": BarterRequest.objects.count(),
            "notifications_after": Notification.objects.count(),
        })
        barter = BarterRequest.objects.get(status="pending")
        self.assertEqual(BarterRequest.objects.count(), count + 1)
        self.assert_notice(Notification.objects.get(), self.sender, self.recipient, "barter_received")
        self.assertNotIn("Private synthetic request", Notification.objects.get().message)
        self.assertEqual(self.finance(), before)
        with self.assertRaises(ValidationError):
            create_barter_request(sender=self.sender, requested_skill=self.requested, message="Duplicate")
        self.assertEqual(Notification.objects.filter(barter=barter).count(), 1)

    def test_both_long_named_participants_can_accept_or_reject_without_duplicates(self):
        self.both_long()
        before = self.finance()
        for status in ("accepted", "rejected"):
            barter = self.make_request()
            self.client.force_login(self.recipient)
            url = reverse("barters:accept" if status == "accepted" else "barters:reject", args=[barter.pk])
            self.assertEqual(self.client.post(url).status_code, 302)
            barter.refresh_from_db()
            self.assertEqual(barter.status, status)
            self.assert_notice(Notification.objects.get(barter=barter), self.recipient, self.sender, "barter_" + status)
            self.assertEqual(self.client.post(url).status_code, 409)
            self.assertEqual(Notification.objects.filter(barter=barter).count(), 1)
        self.assertEqual(self.finance(), before)

    def test_chat_notifications_work_in_both_directions_and_keep_body_private(self):
        self.both_long()
        before = self.finance()
        for actor, recipient in ((self.sender, self.recipient), (self.recipient, self.sender)):
            self.client.force_login(actor)
            url = reverse("barters:chat", args=[self.accepted.pk])
            self.assertEqual(self.client.post(url, {"content": "Private synthetic chat body"}).status_code, 302)
            message = self.accepted.chat_messages.latest("pk")
            item = Notification.objects.get(event_key=f"chat_message:{message.pk}")
            self.assert_notice(item, actor, recipient, "chat_message")
            self.assertNotIn(message.content, item.message)
            count = Notification.objects.count()
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(Notification.objects.count(), count)
        self.assertEqual(self.finance(), before)

    def test_long_names_allow_session_proposal_confirmation_and_decline(self):
        self.both_long()
        before = self.finance()
        for proposer, responder, status in ((self.sender, self.recipient, "confirmed"),
                                            (self.recipient, self.sender, "declined")):
            proposal = propose_session(request_id=self.accepted.pk, proposer=proposer,
                delivered_skill=self.requested, duration_hours=1, scheduled_for=future_time())
            self.assert_notice(Notification.objects.get(session=proposal, event_type="session_proposed"),
                               proposer, responder, "session_proposed")
            respond_to_session(session_id=proposal.pk, actor=responder, status=status)
            proposal.refresh_from_db()
            self.assertEqual(proposal.status, status)
            self.assert_notice(Notification.objects.get(session=proposal, event_type="session_" + status),
                               responder, proposer, "session_" + status)
            with self.assertRaises(ValidationError):
                respond_to_session(session_id=proposal.pk, actor=responder, status=status)
            self.assertEqual(Notification.objects.filter(session=proposal).count(), 2)
        self.assertEqual(self.finance(), before)

    def test_long_names_preserve_settlement_and_transfer_exactly_once(self):
        self.both_long()
        for index, (first, last) in enumerate(((self.sender, self.recipient), (self.recipient, self.sender)), 1):
            session = self.ended(hours=1)
            before = self.finance()
            confirm_completion(session_id=session.pk, actor=first)
            self.assertEqual(self.finance(), before)
            self.assertFalse(Notification.objects.filter(session=session, event_type="session_settled").exists())
            confirm_completion(session_id=session.pk, actor=last)
            session.refresh_from_db()
            self.assertIsNotNone(session.settled_at)
            other = self.recipient if last.pk == self.sender.pk else self.sender
            item = Notification.objects.get(session=session, event_type="session_settled")
            self.assert_notice(item, last, other, "session_settled")
            self.assertEqual(session.credit_transactions.count(), 2)
            self.assertEqual(sorted(session.credit_transactions.values_list("amount", flat=True)), [-1, 1])
            self.assert_balances(sender=5-index, recipient=5+index)
            settled = self.finance()
            with self.assertRaises(ValidationError):
                confirm_completion(session_id=session.pk, actor=last)
            repeated = notify_participant(actor=last, barter=self.accepted, session=session,
                event_type="session_settled", event_id=session.pk)
            self.assertEqual(repeated.pk, item.pk)
            self.assertEqual(Notification.objects.filter(session=session, event_type="session_settled").count(), 1)
            self.assertEqual(self.finance(), settled)

    def test_unicode_and_unusual_valid_names_remain_valid_and_bounded(self):
        for first, last in (("李" * 150, "王" * 150), ("𐐀" * 150, "𐐁" * 150),
                            ("कि" * 75, "का" * 75), ("Anne-Marie" * 15, "O'Neil" * 25)):
            with self.subTest(first_character=first[0]):
                self.names(self.sender, first, last)
                message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Synthetic Unicode QA")
                self.assert_notice(Notification.objects.get(event_key=f"chat_message:{message.pk}"),
                                   self.sender, self.recipient, "chat_message")

    def test_short_names_are_unchanged_for_every_existing_event(self):
        from .services import _notification_message
        self.assertEqual(set(DESCRIPTIONS), set(Notification.Event.values))
        self.names(self.sender, "Asha", "O’Neil")
        for actor in (self.sender, self.stranger):
            for description in DESCRIPTIONS.values():
                self.assertEqual(_notification_message(actor, description),
                                 f"{friendly_name(actor)} {description}.")

    def test_abbreviation_preserves_combining_mark_sequence_at_boundary(self):
        from .services import _notification_message
        self.names(self.sender, "कि" * 75, "का" * 75)
        description = DESCRIPTIONS["chat_message"]
        suffix = f" {description}."
        field = Notification._meta.get_field("message")
        with patch.object(field, "max_length", len(suffix) + 8):
            self.assertEqual(_notification_message(self.sender, description), "कि" * 3 + "…" + suffix)

    def test_exact_boundary_and_model_limit_preserve_entire_event_description(self):
        from .services import _notification_message
        field = Notification._meta.get_field("message")
        description = DESCRIPTIONS["barter_received"]
        suffix = f" {description}."
        budget = field.max_length - len(suffix)
        self.names(self.sender, "A" * 150, "B" * (budget - 151))
        self.assertEqual(_notification_message(self.sender, description), friendly_name(self.sender) + suffix)
        self.sender.last_name += "B"
        self.assertEqual(len(_notification_message(self.sender, description)), field.max_length)
        with patch.object(field, "max_length", len(suffix) + 9):
            self.assertEqual(len(_notification_message(self.sender, description)), len(suffix) + 9)
            self.assertTrue(_notification_message(self.sender, description).endswith(suffix))
        with patch.object(field, "max_length", len(suffix)):
            with self.assertRaises(ValidationError):
                _notification_message(self.sender, description)

    def test_long_names_do_not_bypass_participant_or_inbox_permissions(self):
        self.both_long()
        before = self.finance()
        message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Private synthetic notes")
        item = Notification.objects.get(event_key=f"chat_message:{message.pk}")
        count = Notification.objects.count()
        with self.assertRaises(PermissionDenied):
            notify_participant(actor=self.stranger, barter=self.accepted, event_type="chat_message", event_id=message.pk)
        self.client.force_login(self.stranger)
        self.assertNotContains(self.client.get(reverse("notifications:inbox")), item.message)
        self.assertEqual(self.client.get(reverse("notifications:open", args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("notifications:read", args=[item.pk])).status_code, 404)
        self.assertEqual(Notification.objects.count(), count)
        self.assertEqual(self.finance(), before)

    def test_end_to_end_http_workflow_with_long_names_and_locmem_delivery(self):
        self.both_long()
        for user in (self.sender, self.recipient):
            EmailVerification.objects.create(user=user, email=user.email,
                                             legacy_access=False, verified_at=timezone.now())

        def post_as(actor, url, data=None, expected=302):
            self.client.force_login(actor)
            with self.captureOnCommitCallbacks(execute=True):
                response = self.client.post(url, data or {})
            self.assertEqual(response.status_code, expected)

        post_as(self.sender, reverse("barters:create", args=[self.requested.pk]), {
            "message": "Private end-to-end request", "offered_skill": self.offered.pk,
        })
        barter = BarterRequest.objects.get(status="pending")
        post_as(self.recipient, reverse("barters:accept", args=[barter.pk]))
        post_as(self.sender, reverse("barters:chat", args=[barter.pk]), {"content": "Private end-to-end notes"})
        post_as(self.sender, reverse("barters:sessions", args=[barter.pk]), {
            "action": "propose", "input_timezone": "UTC", "duration_hours": 2,
            "delivered_skill": self.requested.pk, "scheduled_for": future_time().strftime("%Y-%m-%dT%H:%M"),
        })
        session = barter.session_proposals.get()
        post_as(self.recipient, reverse("barters:session_confirm", args=[session.pk]))
        completion = reverse("credits:complete", args=[session.pk])
        post_as(self.sender, completion, expected=409)
        self.assert_balances()
        self.assertEqual(len(mail.outbox), 5)
        # Freeze only the isolated test clock; leave the scheduled instant intact.
        with patch("credits.services.timezone.now", return_value=session.ends_at + timedelta(seconds=1)):
            post_as(self.sender, completion)
            self.assert_balances()
            self.assertEqual(len(mail.outbox), 5)
            post_as(self.recipient, completion)
            post_as(self.recipient, completion, expected=409)
        self.assert_balances(sender=3, recipient=7)
        self.assertEqual(session.credit_transactions.count(), 2)
        items = list(Notification.objects.filter(barter=barter))
        self.assertEqual(len(items), 6)
        for item in items:
            actor, recipient = ((self.sender, self.recipient) if item.recipient_id == self.recipient.pk
                                else (self.recipient, self.sender))
            self.assert_notice(item, actor, recipient, item.event_type)
        self.assertEqual(len(mail.outbox), 7)
        settlement = {message.to[0]: message for message in mail.outbox[-2:]}
        self.assertEqual(set(settlement), {self.sender.email, self.recipient.email})
        self.assertIn("You spent 2 time credits.", settlement[self.sender.email].body)
        self.assertIn("You earned 2 time credits.", settlement[self.recipient.email].body)
        for message in mail.outbox:
            self.assertNotIn("Private end-to-end", message.body)
