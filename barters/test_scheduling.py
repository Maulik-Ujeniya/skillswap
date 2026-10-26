from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, transaction
from django.test import Client, TestCase
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from .models import BarterMessage, BarterRequest, BarterSession
from .scheduling_forms import SessionProposalForm
from .scheduling_services import propose_session, respond_to_session
from .services import send_barter_message, transition_barter_request
from .test_chat import AcceptedBarterFixtures
from .tests import make_skill


User = get_user_model()


def future_time(days=3):
    return (timezone.now() + timedelta(days=days)).replace(second=0, microsecond=0)


def time_input(value=None):
    return timezone.localtime(value or future_time()).strftime("%Y-%m-%dT%H:%M")


class SessionFixtures(AcceptedBarterFixtures):
    def make_proposal(self, proposer=None):
        return propose_session(request_id=self.accepted.pk, proposer=proposer or self.sender, scheduled_for=future_time(), delivered_skill=self.requested, duration_hours=1)


class BarterSessionModelTests(SessionFixtures, TestCase):
    def test_relationships_default_status_and_timestamps(self):
        proposal = self.make_proposal()
        self.assertEqual(self.accepted.session_proposals.get(), proposal)
        self.assertEqual(self.sender.proposed_barter_sessions.get(), proposal)
        self.assertEqual(proposal.status, "pending")
        self.assertIsNotNone(proposal.created_at)
        self.assertIsNotNone(proposal.updated_at)
        proposal.full_clean()

    def test_model_rejects_past_and_naive_times(self):
        for value in [timezone.now() - timedelta(days=1), timezone.make_naive(future_time())]:
            with self.subTest(value=value):
                proposal = BarterSession(barter_request=self.accepted, proposed_by=self.sender, scheduled_for=value)
                with self.assertRaises(ValidationError) as caught:
                    proposal.full_clean()
                self.assertIn("scheduled_for", caught.exception.message_dict)

    def test_model_rejects_unrelated_proposer_and_nonaccepted_barter(self):
        pending = self.make_request()
        for barter, proposer, field in [(self.accepted, self.stranger, "proposed_by"), (pending, self.sender, "barter_request")]:
            with self.subTest(field=field):
                proposal = BarterSession(barter_request=barter, proposed_by=proposer, scheduled_for=future_time(), delivered_skill=self.requested, duration_hours=1)
                with self.assertRaises(ValidationError) as caught:
                    proposal.full_clean()
                self.assertIn(field, caught.exception.message_dict)

    def test_new_proposals_must_be_pending(self):
        proposal = BarterSession(barter_request=self.accepted, proposed_by=self.sender, scheduled_for=future_time(), status="confirmed")
        with self.assertRaises(ValidationError) as caught:
            proposal.full_clean()
        self.assertIn("status", caught.exception.message_dict)

    def test_database_rejects_invalid_status(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender, scheduled_for=future_time(), status="invented")

    def test_submitted_proposal_time_and_proposer_are_immutable(self):
        for field, value in [("scheduled_for", future_time(5)), ("proposed_by", self.recipient)]:
            with self.subTest(field=field):
                proposal = self.make_proposal()
                setattr(proposal, field, value)
                with self.assertRaises(ValidationError) as caught:
                    proposal.full_clean()
                self.assertIn(field, caught.exception.message_dict)

    def test_final_status_cannot_be_reopened_and_historical_sessions_remain_valid(self):
        for status in ["confirmed", "declined"]:
            with self.subTest(status=status):
                proposal = self.make_proposal()
                respond_to_session(session_id=proposal.pk, actor=self.recipient, status=status)
                BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=timezone.now() - timedelta(days=2))
                proposal.refresh_from_db()
                proposal.full_clean()
                proposal.status = "pending"
                with self.assertRaises(ValidationError) as caught:
                    proposal.full_clean()
                self.assertIn("status", caught.exception.message_dict)

    def test_form_rejects_invalid_or_past_values(self):
        for value in ["", "not-a-date", "2026-02-30T10:00", time_input(timezone.now() - timedelta(days=1)), time_input(timezone.now())]:
            with self.subTest(value=value):
                form = SessionProposalForm(data={"scheduled_for": value})
                self.assertFalse(form.is_valid())
                self.assertIn("scheduled_for", form.errors)

    def test_form_converts_explicitly_labelled_application_timezone(self):
        future = future_time()
        with timezone.override("Asia/Kolkata"):
            form = SessionProposalForm(data={"scheduled_for": time_input(future), "delivered_skill": self.requested.pk, "duration_hours": 1}, barter=self.accepted)
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["scheduled_for"], future)
            self.assertIn("Asia/Kolkata", form.fields["scheduled_for"].label)
            self.assertTrue(timezone.is_aware(form.cleaned_data["scheduled_for"]))

    def test_service_checks_participation_accepted_status_and_time(self):
        with self.assertRaises(PermissionDenied):
            propose_session(request_id=self.accepted.pk, proposer=self.stranger, scheduled_for=future_time(), delivered_skill=self.requested, duration_hours=1)
        pending = self.make_request()
        with self.assertRaises(PermissionDenied):
            propose_session(request_id=pending.pk, proposer=self.sender, scheduled_for=future_time(), delivered_skill=self.requested, duration_hours=1)
        with self.assertRaises(ValidationError):
            propose_session(request_id=self.accepted.pk, proposer=self.sender, scheduled_for=timezone.now() - timedelta(minutes=1), delivered_skill=self.requested, duration_hours=1)
        self.assertFalse(BarterSession.objects.exists())


class BarterSessionViewTests(SessionFixtures, TestCase):
    def setUp(self):
        self.url = reverse("barters:sessions", args=[self.accepted.pk])
        self.client.force_login(self.sender)

    def test_both_participants_can_view_and_propose(self):
        for actor in [self.sender, self.recipient]:
            with self.subTest(actor=actor.username):
                self.client.force_login(actor)
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "barters/sessions.html")
                self.assertContains(response, "All times on this page are shown in Asia/Kolkata.")
                self.assertIn("no-store", response.headers["Cache-Control"])
                response = self.client.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1}, follow=True)
                self.assertRedirects(response, self.url)
                self.assertContains(response, "Session proposed.")
        self.assertEqual(set(BarterSession.objects.values_list("proposed_by_id", flat=True)), {self.sender.pk, self.recipient.pk})

    def test_proposer_barter_and_status_are_derived_server_side(self):
        response = self.client.post(self.url, {
            "scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1, "proposed_by": self.stranger.pk,
            "proposed_by_id": self.stranger.pk, "barter_request": 999999,
            "status": "confirmed", "created_at": "2000-01-01",
        })
        self.assertRedirects(response, self.url)
        proposal = BarterSession.objects.get()
        self.assertEqual(proposal.proposed_by, self.sender)
        self.assertEqual(proposal.barter_request, self.accepted)
        self.assertEqual(proposal.status, "pending")
        self.assertNotEqual(proposal.created_at.year, 2000)

    def test_invalid_date_shows_error_without_creating_proposal(self):
        for value in ["invalid", time_input(timezone.now() - timedelta(days=1))]:
            response = self.client.post(self.url, {"scheduled_for": value})
            self.assertEqual(response.status_code, 200)
            self.assertIn("scheduled_for", response.context["form"].errors)
        self.assertFalse(BarterSession.objects.exists())

    def test_guest_cannot_view_propose_or_respond(self):
        proposal = self.make_proposal()
        guest = Client()
        self.assertRedirects(guest.get(self.url), reverse("accounts:login") + "?next=" + self.url)
        self.assertEqual(guest.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1}).status_code, 302)
        self.assertEqual(guest.post(reverse("barters:session_confirm", args=[proposal.pk])).status_code, 302)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, "pending")

    def test_unrelated_users_and_superusers_cannot_access_or_manage_sessions(self):
        proposal = self.make_proposal()
        self.stranger.is_staff = self.stranger.is_superuser = True
        self.stranger.save()
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1, "proposed_by": self.sender.pk}).status_code, 404)
        for route in ["barters:session_confirm", "barters:session_decline"]:
            self.assertEqual(self.client.post(reverse(route, args=[proposal.pk])).status_code, 404)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, "pending")

    def test_nonaccepted_barters_reject_view_creation_and_responses(self):
        for status in ["pending", "rejected", "cancelled"]:
            skill = make_skill(self.recipient, status + " scheduling skill")
            barter = BarterRequest.objects.create(sender=self.sender, recipient=self.recipient, requested_skill=skill, message="Status validation")
            if status != "pending":
                transition_barter_request(request_id=barter.pk, actor=self.sender if status == "cancelled" else self.recipient, status=status)
            # Simulate an invalid legacy row to test response-time checks too.
            proposal = BarterSession.objects.create(barter_request=barter, proposed_by=self.sender, scheduled_for=future_time())
            self.client.force_login(self.recipient)
            url = reverse("barters:sessions", args=[barter.pk])
            with self.subTest(status=status):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1}).status_code, 403)
                self.assertEqual(self.client.post(reverse("barters:session_confirm", args=[proposal.pk])).status_code, 403)
                proposal.refresh_from_db()
                self.assertEqual(proposal.status, "pending")

    def test_confirmation_and_decline_by_the_other_participant(self):
        for proposer, responder, action, expected in [
            (self.sender, self.recipient, "session_confirm", "confirmed"),
            (self.recipient, self.sender, "session_decline", "declined"),
        ]:
            with self.subTest(action=action):
                proposal = self.make_proposal(proposer)
                previous_update = proposal.updated_at
                self.client.force_login(responder)
                response = self.client.post(reverse("barters:" + action, args=[proposal.pk]), {"status": "invented"}, follow=True)
                self.assertRedirects(response, self.url)
                proposal.refresh_from_db()
                self.assertEqual(proposal.status, expected)
                self.assertGreaterEqual(proposal.updated_at, previous_update)
                self.assertContains(response, proposal.get_status_display())

    def test_proposers_cannot_confirm_or_decline_their_own_proposals(self):
        for proposer in [self.sender, self.recipient]:
            proposal = self.make_proposal(proposer)
            self.client.force_login(proposer)
            for route in ["barters:session_confirm", "barters:session_decline"]:
                self.assertEqual(self.client.post(reverse(route, args=[proposal.pk])).status_code, 403)
            proposal.refresh_from_db()
            self.assertEqual(proposal.status, "pending")

    def test_answered_proposals_cannot_be_changed_or_replayed(self):
        for final in ["confirmed", "declined"]:
            proposal = self.make_proposal()
            respond_to_session(session_id=proposal.pk, actor=self.recipient, status=final)
            proposal.refresh_from_db()
            updated = proposal.updated_at
            self.client.force_login(self.recipient)
            for route in ["barters:session_confirm", "barters:session_decline"]:
                self.assertEqual(self.client.post(reverse(route, args=[proposal.pk])).status_code, 409)
                proposal.refresh_from_db()
                self.assertEqual(proposal.status, final)
                self.assertEqual(proposal.updated_at, updated)

    def test_expired_proposal_cannot_be_confirmed_but_can_be_declined(self):
        proposal = self.make_proposal()
        BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=timezone.now() - timedelta(minutes=1))
        self.client.force_login(self.recipient)
        confirm_url = reverse("barters:session_confirm", args=[proposal.pk])
        response = self.client.get(self.url)
        self.assertNotContains(response, 'action="' + confirm_url + '"')
        response = self.client.post(confirm_url)
        self.assertEqual(response.status_code, 409)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, "pending")
        self.assertRedirects(self.client.post(reverse("barters:session_decline", args=[proposal.pk])), self.url)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, "declined")

    def test_response_actions_are_post_only(self):
        proposal = self.make_proposal()
        self.client.force_login(self.recipient)
        for route in ["barters:session_confirm", "barters:session_decline"]:
            self.assertEqual(self.client.get(reverse(route, args=[proposal.pk])).status_code, 405)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, "pending")

    def test_csrf_protects_creation_and_both_response_actions(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.sender)
        self.assertEqual(client.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1}).status_code, 403)
        client.get(self.url)
        self.assertRedirects(client.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1, "csrfmiddlewaretoken": client.cookies["csrftoken"].value}), self.url)
        for route, expected in [("barters:session_confirm", "confirmed"), ("barters:session_decline", "declined")]:
            proposal = self.make_proposal()
            other = Client(enforce_csrf_checks=True)
            other.force_login(self.recipient)
            url = reverse(route, args=[proposal.pk])
            self.assertEqual(other.post(url).status_code, 403)
            other.get(self.url)
            self.assertRedirects(other.post(url, {"csrfmiddlewaretoken": other.cookies["csrftoken"].value}), self.url)
            proposal.refresh_from_db()
            self.assertEqual(proposal.status, expected)

    def test_session_controls_match_proposer_and_current_status(self):
        proposal = self.make_proposal()
        confirm = 'action="' + reverse("barters:session_confirm", args=[proposal.pk]) + '"'
        decline = 'action="' + reverse("barters:session_decline", args=[proposal.pk]) + '"'
        response = self.client.get(self.url)
        self.assertContains(response, "Waiting for the other participant")
        self.assertNotContains(response, confirm)
        self.assertNotContains(response, decline)
        self.client.force_login(self.recipient)
        response = self.client.get(self.url)
        self.assertContains(response, confirm)
        self.assertContains(response, decline)
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        response = self.client.get(self.url)
        self.assertNotContains(response, confirm)
        self.assertNotContains(response, decline)

    def test_sessions_are_scoped_to_the_barter_in_the_url(self):
        first = self.make_proposal()
        other = self.make_request()
        transition_barter_request(request_id=other.pk, actor=self.recipient, status="accepted")
        propose_session(request_id=other.pk, proposer=self.sender, scheduled_for=future_time(5), delivered_skill=self.requested, duration_hours=1)
        response = self.client.get(self.url, {"barter_request": other.pk})
        self.assertEqual(list(response.context["session_proposals"]), [first])

    def test_links_on_accepted_cards_and_chat_and_empty_state(self):
        response = self.client.get(self.url)
        self.assertContains(response, "No session proposals yet.")
        self.assertContains(response, 'type="datetime-local"')
        self.assertContains(self.client.get(reverse("barters:my_requests")), 'href="' + self.url + '"')
        self.assertContains(self.client.get(reverse("barters:chat", args=[self.accepted.pk])), 'href="' + self.url + '"')
        pending = self.make_request()
        self.assertNotContains(self.client.get(reverse("barters:my_requests")), 'href="' + reverse("barters:sessions", args=[pending.pk]) + '"')

    def test_refresh_does_not_duplicate_a_proposal(self):
        response = self.client.post(self.url, {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1})
        self.assertEqual(response.status_code, 302)
        self.client.get(response.url)
        self.client.get(response.url)
        self.assertEqual(BarterSession.objects.count(), 1)

    def test_invalid_action_missing_ids_and_unsupported_methods(self):
        proposal = self.make_proposal()
        with self.assertRaises(ValidationError):
            respond_to_session(session_id=proposal.pk, actor=self.recipient, status="pending")
        self.assertEqual(self.client.get(reverse("barters:sessions", args=[999999])).status_code, 404)
        self.client.force_login(self.recipient)
        self.assertEqual(self.client.post(reverse("barters:session_confirm", args=[999999])).status_code, 404)
        self.assertEqual(self.client.put(self.url, "scheduled_for=ignored").status_code, 405)

    def test_scheduling_preserves_barter_and_chat_data(self):
        message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Preserve this conversation")
        before = BarterRequest.objects.filter(pk=self.accepted.pk).values().get()
        proposal = self.make_proposal()
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        self.assertEqual(BarterRequest.objects.filter(pk=self.accepted.pk).values().get(), before)
        self.assertEqual(BarterMessage.objects.get(pk=message.pk).content, "Preserve this conversation")


class ConcurrentSchedulingTests(TransactionTestCase):
    def test_competing_confirm_and_decline_have_one_winner(self):
        sender = User.objects.create_user(username="session_sender")
        recipient = User.objects.create_user(username="session_recipient")
        skill = make_skill(recipient)
        barter = BarterRequest.objects.create(sender=sender, recipient=recipient, requested_skill=skill, message="Scheduling concurrency")
        transition_barter_request(request_id=barter.pk, actor=recipient, status="accepted")
        proposal = propose_session(request_id=barter.pk, proposer=sender, scheduled_for=future_time(), delivered_skill=skill, duration_hours=1)
        barrier = Barrier(2)

        def respond(status):
            close_old_connections()
            try:
                actor = User.objects.get(pk=recipient.pk)
                barrier.wait(timeout=10)
                try:
                    respond_to_session(session_id=proposal.pk, actor=actor, status=status)
                    return "changed"
                except ValidationError:
                    return "final"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(respond, ["confirmed", "declined"]))
        self.assertEqual(sorted(results), ["changed", "final"])
        proposal.refresh_from_db()
        self.assertIn(proposal.status, ["confirmed", "declined"])
