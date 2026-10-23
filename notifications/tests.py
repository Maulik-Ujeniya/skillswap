from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, RequestFactory, TestCase, TransactionTestCase
from django.urls import reverse

from barters.models import BarterMessage, BarterRequest, BarterSession
from barters.services import create_barter_request, send_barter_message, transition_barter_request
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time, time_input
from barters.tests import make_skill
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures, ended_session
from reviews.services import submit_review
from .context_processors import unread_notifications
from .models import Notification
from .services import notify_participant

User = get_user_model()


class NotificationFixtures(CreditFixtures):
    def setUp(self):
        Notification.objects.all().delete()

    def proposal(self, proposer=None):
        return propose_session(request_id=self.accepted.pk, proposer=proposer or self.sender,
            delivered_skill=self.requested, duration_hours=1, scheduled_for=future_time())

    def message_to_sender(self, content="A private chat body"):
        return send_barter_message(request_id=self.accepted.pk, sender=self.recipient, content=content)


class NotificationEventTests(NotificationFixtures, TestCase):
    def test_new_request_notifies_only_recipient_without_private_content(self):
        barter = create_barter_request(sender=self.sender, requested_skill=self.requested,
                                       offered_skill=self.offered, message="Private request body")
        item = Notification.objects.get()
        self.assertEqual((item.recipient, item.event_type, item.barter), (self.recipient, "barter_received", barter))
        self.assertFalse(item.is_read)
        self.assertIsNone(item.read_at)
        self.assertIsNotNone(item.created_at)
        self.assertNotIn("Private request body", item.message)
        self.assertEqual(item.destination, reverse("barters:my_requests") + f"#barter-{barter.pk}")

    def test_accept_and_reject_notify_sender_only(self):
        for status in ["accepted", "rejected"]:
            barter = self.make_request()
            transition_barter_request(request_id=barter.pk, actor=self.recipient, status=status)
            item = Notification.objects.get(barter=barter)
            self.assertEqual((item.recipient, item.event_type), (self.sender, "barter_" + status))
            with self.assertRaises(ValidationError):
                transition_barter_request(request_id=barter.pk, actor=self.recipient, status=status)
            self.assertEqual(Notification.objects.filter(barter=barter).count(), 1)
        self.assertFalse(Notification.objects.filter(recipient=self.recipient).exists())

    def test_cancel_and_invalid_requests_do_not_notify(self):
        barter = self.make_request()
        transition_barter_request(request_id=barter.pk, actor=self.sender, status="cancelled")
        with self.assertRaises(ValidationError):
            create_barter_request(sender=self.recipient, requested_skill=self.requested, message="Self request")
        self.assertFalse(Notification.objects.exists())

    def test_chat_notifies_other_participant_in_both_directions(self):
        for actor, recipient in [(self.sender, self.recipient), (self.recipient, self.sender)]:
            message = send_barter_message(request_id=self.accepted.pk, sender=actor, content="Secret lesson notes")
            item = Notification.objects.get(event_key=f"chat_message:{message.pk}")
            self.assertEqual((item.recipient, item.event_type), (recipient, "chat_message"))
            self.assertEqual(item.destination, reverse("barters:chat", args=[self.accepted.pk]))
            self.assertNotIn(message.content, item.message)

    def test_chat_invalid_content_and_unrelated_actor_do_not_notify(self):
        with self.assertRaises(ValidationError):
            send_barter_message(request_id=self.accepted.pk, sender=self.sender, content=" ")
        with self.assertRaises(PermissionDenied):
            send_barter_message(request_id=self.accepted.pk, sender=self.stranger, content="Unauthorized")
        self.assertFalse(Notification.objects.exists())

    def test_session_proposed_confirmed_and_declined_recipients(self):
        for proposer, responder, status in [(self.sender, self.recipient, "confirmed"), (self.recipient, self.sender, "declined")]:
            proposal = self.proposal(proposer)
            first = Notification.objects.get(session=proposal, event_type="session_proposed")
            self.assertEqual(first.recipient, responder)
            respond_to_session(session_id=proposal.pk, actor=responder, status=status)
            second = Notification.objects.get(session=proposal, event_type="session_" + status)
            self.assertEqual(second.recipient, proposer)
            self.assertEqual(second.destination, reverse("barters:sessions", args=[self.accepted.pk]) + f"#session-{proposal.pk}")

    def test_replayed_and_unauthorized_session_actions_do_not_duplicate(self):
        proposal = self.proposal()
        with self.assertRaises(PermissionDenied):
            respond_to_session(session_id=proposal.pk, actor=self.sender, status="confirmed")
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        with self.assertRaises(ValidationError):
            respond_to_session(session_id=proposal.pk, actor=self.recipient, status="declined")
        self.assertEqual(Notification.objects.filter(session=proposal).count(), 2)

    def test_only_successful_settlement_notifies_other_participant_once(self):
        for first, last in [(self.sender, self.recipient), (self.recipient, self.sender)]:
            session = self.ended(hours=1)
            confirm_completion(session_id=session.pk, actor=first)
            self.assertFalse(Notification.objects.filter(session=session, event_type="session_settled").exists())
            confirm_completion(session_id=session.pk, actor=last)
            item = Notification.objects.get(session=session, event_type="session_settled")
            self.assertEqual(item.recipient, first)
            self.assertNotEqual(item.recipient, last)
            self.assertEqual(session.credit_transactions.count(), 2)
            with self.assertRaises(ValidationError):
                confirm_completion(session_id=session.pk, actor=last)
            self.assertEqual(Notification.objects.filter(session=session, event_type="session_settled").count(), 1)

    def test_failed_insufficient_funds_settlement_creates_no_notification(self):
        session = self.ended(hours=6)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=session.pk, actor=self.sender)
        self.assertFalse(Notification.objects.filter(event_type="session_settled").exists())
        self.assert_balances()

    def test_outer_transaction_rollback_removes_event_and_notification(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.message_to_sender()
            self.assertEqual(Notification.objects.count(), 1)
            raise RuntimeError("Abort operation")
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(BarterMessage.objects.exists())

    def test_notification_failure_rolls_back_underlying_message(self):
        with patch("barters.services.notify_participant", side_effect=IntegrityError("Write failed")):
            with self.assertRaises(IntegrityError):
                self.message_to_sender()
        self.assertFalse(BarterMessage.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_ledger_failure_creates_no_settlement_notification(self):
        session = self.ended(hours=1)
        confirm_completion(session_id=session.pk, actor=self.sender)
        with patch("credits.services.CreditTransaction.objects.bulk_create", side_effect=IntegrityError("Ledger failed")):
            with self.assertRaises(IntegrityError):
                confirm_completion(session_id=session.pk, actor=self.recipient)
        self.assertFalse(Notification.objects.filter(event_type="session_settled").exists())
        self.assert_balances()

    def test_retrying_delivery_is_idempotent(self):
        message = self.message_to_sender()
        for _ in range(2):
            notify_participant(actor=self.recipient, barter=self.accepted, event_type="chat_message", event_id=message.pk)
        self.assertEqual(Notification.objects.count(), 1)

    def test_unauthorized_delivery_rejected_and_self_delivery_skipped(self):
        with self.assertRaises(PermissionDenied):
            notify_participant(actor=self.stranger, barter=self.accepted, event_type="chat_message", event_id=1)
        invalid = BarterRequest(sender=self.sender, recipient=self.sender)
        self.assertIsNone(notify_participant(actor=self.sender, barter=invalid, event_type="barter_received", event_id=1))
        self.assertFalse(Notification.objects.exists())

    def test_review_and_user_save_do_not_add_unrequested_events(self):
        session = self.ended(hours=1)
        confirm_completion(session_id=session.pk, actor=self.sender)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        before = list(Notification.objects.values())
        submit_review(session_id=session.pk, reviewer=self.sender, rating=5)
        self.sender.save()
        self.assertEqual(list(Notification.objects.values()), before)


class NotificationSecurityAndViewTests(NotificationFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.message_to_sender()
        self.item = Notification.objects.get()
        self.url = reverse("notifications:inbox")
        self.read = reverse("notifications:read", args=[self.item.pk])
        self.open = reverse("notifications:open", args=[self.item.pk])
        self.client.force_login(self.sender)

    def test_inbox_is_private_with_read_state_time_and_link(self):
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Other direction")
        other = Notification.objects.exclude(recipient=self.sender).get()
        response = self.client.get(self.url, {"recipient": self.recipient.pk})
        self.assertContains(response, self.item.message)
        self.assertContains(response, "Unread")
        self.assertContains(response, 'href="' + self.open + '"')
        self.assertNotContains(response, other.message)
        self.assertEqual(list(response.context["page_obj"]), [self.item])
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_login_required_for_inbox_open_and_read(self):
        guest = Client()
        for url, method in [(self.url, guest.get), (self.open, guest.get), (self.read, guest.post)]:
            self.assertEqual(method(url).status_code, 302)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_read)

    def test_other_user_and_superuser_cannot_open_or_mark_notification(self):
        self.stranger.is_superuser = self.stranger.is_staff = True
        self.stranger.save()
        for actor in [self.recipient, self.stranger]:
            self.client.force_login(actor)
            self.assertEqual(self.client.get(self.open).status_code, 404)
            self.assertEqual(self.client.post(self.read).status_code, 404)
            self.assertNotContains(self.client.get(self.url), self.item.message)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_read)

    def test_mark_read_is_post_only_csrf_protected_and_idempotent(self):
        self.assertEqual(self.client.get(self.read).status_code, 405)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.sender)
        self.assertEqual(secure.post(self.read).status_code, 403)
        secure.get(self.url)
        response = secure.post(self.read, {"csrfmiddlewaretoken": secure.cookies["csrftoken"].value})
        self.assertRedirects(response, self.url)
        self.item.refresh_from_db()
        first = (self.item.read_at, self.item.updated_at)
        self.assertTrue(self.item.is_read)
        self.assertIsNotNone(self.item.read_at)
        self.client.post(self.read)
        self.item.refresh_from_db()
        self.assertEqual((self.item.read_at, self.item.updated_at), first)
        response = self.client.get(self.url)
        self.assertContains(response, "Read")
        self.assertNotContains(response, 'action="' + self.read + '"')

    def test_open_and_inbox_refresh_never_mark_read_or_duplicate(self):
        for _ in range(2):
            self.assertRedirects(self.client.get(self.open), self.item.destination, fetch_redirect_response=False)
            self.client.get(self.url)
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_read)
        self.assertEqual(Notification.objects.count(), 1)

    def test_mark_read_ignores_unsafe_redirect_and_identity_inputs(self):
        response = self.client.post(self.read, {"next": "https://evil.example", "destination": "//evil.example", "recipient": self.stranger.pk})
        self.assertRedirects(response, self.url)
        self.item.refresh_from_db()
        self.assertEqual(self.item.recipient, self.sender)

    def test_destination_validator_and_open_reject_unsafe_or_unrelated_paths(self):
        for value in ["https://evil.example", "//evil.example", "/\\evil.example", "/%2f%2fevil.example", "javascript:alert(1)",
                      "/admin/", "/barters/999999/chat/", self.item.destination + "?next=https://evil.example"]:
            with self.subTest(value=value):
                self.item.destination = value
                with self.assertRaises(ValidationError):
                    self.item.full_clean()
                Notification.objects.filter(pk=self.item.pk).update(destination=value)
                self.assertEqual(self.client.get(self.open).status_code, 410)
                self.assertNotContains(self.client.get(self.url), 'href="' + value + '"')

    def test_deleted_barter_notification_remains_readable_without_broken_link(self):
        self.accepted.delete()
        self.item.refresh_from_db()
        self.assertIsNone(self.item.barter_id)
        response = self.client.get(self.url)
        self.assertContains(response, "This record is no longer available.")
        self.assertNotContains(response, 'href="' + self.open + '"')
        self.assertContains(self.client.get(self.open), "Record unavailable", status_code=410)
        self.assertRedirects(self.client.post(self.read), self.url)

    def test_deleted_session_or_changed_access_gives_graceful_unavailable(self):
        proposal = self.proposal()
        item = Notification.objects.get(session=proposal)
        self.client.force_login(self.recipient)
        url = reverse("notifications:open", args=[item.pk])
        proposal.delete()
        self.assertEqual(self.client.get(url).status_code, 410)
        self.client.force_login(self.sender)
        BarterRequest.objects.filter(pk=self.accepted.pk).update(sender=self.stranger)
        self.assertEqual(self.client.get(self.open).status_code, 410)

    def test_nonaccepted_chat_and_session_destinations_are_unavailable(self):
        proposal = self.proposal()
        item = Notification.objects.get(session=proposal)
        BarterRequest.objects.filter(pk=self.accepted.pk).update(status="cancelled")
        self.assertEqual(self.client.get(self.open).status_code, 410)
        self.client.force_login(self.recipient)
        self.assertEqual(self.client.get(reverse("notifications:open", args=[item.pk])).status_code, 410)

    def test_messages_are_escaped_and_chat_body_not_in_inbox(self):
        Notification.objects.filter(pk=self.item.pk).update(message="<script>bad</script>")
        response = self.client.get(self.url)
        self.assertContains(response, "&lt;script&gt;bad&lt;/script&gt;")
        self.assertNotContains(response, "<script>bad</script>")
        self.assertNotContains(response, "A private chat body")

    def test_newest_first_pagination_and_invalid_page(self):
        for i in range(22):
            self.message_to_sender(content=f"Message {i}")
        response = self.client.get(self.url, {"page": "invalid"})
        ids = [item.pk for item in response.context["page_obj"]]
        self.assertEqual(len(ids), 20)
        self.assertEqual(ids, sorted(ids, reverse=True))
        response = self.client.get(self.url, {"page": 2})
        self.assertEqual(len(response.context["page_obj"]), 3)

    def test_navbar_unread_count_is_recipient_scoped_and_updates(self):
        self.message_to_sender()
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="For other user")
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, 'href="' + self.url + '"')
        self.assertContains(response, 'aria-label="2 unread notifications"')
        self.client.post(self.read)
        self.assertContains(self.client.get(reverse("accounts:dashboard")), 'aria-label="1 unread notifications"')
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("core:home")), 'href="' + self.url + '"')

    def test_context_processor_is_lazy_and_anonymous_has_no_query(self):
        request = RequestFactory().get("/")
        request.user = self.sender
        with self.assertNumQueries(0):
            value = unread_notifications(request)["notification_unread_count"]
        with self.assertNumQueries(1):
            self.assertEqual(str(value), "1")
            self.assertEqual(str(value), "1")
        from django.contrib.auth.models import AnonymousUser
        request.user = AnonymousUser()
        with self.assertNumQueries(0):
            self.assertEqual(str(unread_notifications(request)["notification_unread_count"]), "0")

    def test_superuser_admin_can_inspect_delivery_without_changing_it(self):
        self.stranger.is_superuser = self.stranger.is_staff = True
        self.stranger.save()
        model_admin = admin.site._registry[Notification]
        request = RequestFactory().get("/admin/")
        request.user = self.stranger
        self.assertTrue(model_admin.get_queryset(request).filter(pk=self.item.pk).exists())
        self.assertTrue(model_admin.has_view_permission(request, self.item))
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_change_permission(request, self.item))
        self.assertFalse(model_admin.has_delete_permission(request, self.item))
        self.assertFalse(model_admin.get_actions(request))

    def test_unknown_ids_and_unsupported_methods(self):
        self.assertEqual(self.client.post(reverse("notifications:read", args=[999999])).status_code, 404)
        self.assertEqual(self.client.get(reverse("notifications:open", args=[999999])).status_code, 404)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.assertEqual(self.client.post(self.open).status_code, 405)
        self.assertEqual(self.client.put(self.read).status_code, 405)

    def test_db_constraints_and_model_message_validation(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(recipient=self.sender, event_type=self.item.event_type,
                event_key=self.item.event_key, message="Duplicate", destination=self.item.destination)
        for changes in [{"event_type": "invented"}, {"is_read": True}]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                Notification.objects.filter(pk=self.item.pk).update(**changes)
        self.item.message = " "
        with self.assertRaises(ValidationError):
            self.item.full_clean()

    def test_post_then_get_refresh_creates_only_one_notification_per_event(self):
        before = Notification.objects.count()
        self.client.force_login(self.recipient)
        url = reverse("barters:chat", args=[self.accepted.pk])
        response = self.client.post(url, {"content": "Refresh-safe chat"})
        self.assertEqual(response.status_code, 302)
        self.client.get(response.url)
        self.client.get(response.url)
        self.assertEqual(Notification.objects.count(), before + 1)


class NotificationMigrationTests(TransactionTestCase):
    def test_migration_creates_no_historical_notifications(self):
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        executor.migrate([("notifications", None)])
        try:
            historical = MigrationExecutor(connection).loader.project_state([("barters", "0004_bartersession_delivered_skill_and_more")]).apps
            OldUser = historical.get_model("auth", "User")
            OldSkill = historical.get_model("skills", "SkillListing")
            OldBarter = historical.get_model("barters", "BarterRequest")
            sender = OldUser.objects.create(username="historical_sender")
            recipient = OldUser.objects.create(username="historical_recipient")
            skill = OldSkill.objects.create(owner_id=recipient.pk, title="Existing skill", category="technology",
                description="Existing data", proficiency_level="advanced", availability_status="available")
            barter = OldBarter.objects.create(sender_id=sender.pk, recipient_id=recipient.pk, requested_skill_id=skill.pk,
                message="Historical request", status="accepted")
            old = OldBarter.objects.filter(pk=barter.pk).values().get()
            MigrationExecutor(connection).migrate(leaves)
            self.assertFalse(Notification.objects.exists())
            self.assertEqual(BarterRequest.objects.filter(pk=barter.pk).values().get(), old)
        finally:
            MigrationExecutor(connection).migrate(leaves)


class ConcurrentNotificationTests(TransactionTestCase):
    def test_concurrent_delivery_of_same_event_creates_one_notification(self):
        sender = User.objects.create_user(username="notify_sender")
        recipient = User.objects.create_user(username="notify_recipient")
        skill = make_skill(recipient)
        barter = BarterRequest.objects.create(sender=sender, recipient=recipient, requested_skill=skill,
                                             message="Concurrent notifications", status="accepted")
        barrier = Barrier(2)

        def deliver(_):
            close_old_connections()
            try:
                actor = User.objects.get(pk=sender.pk)
                parent = BarterRequest.objects.get(pk=barter.pk)
                barrier.wait(timeout=15)
                return notify_participant(actor=actor, barter=parent, event_type="chat_message", event_id=123).pk
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            ids = list(executor.map(deliver, [1, 2]))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(Notification.objects.count(), 1)
