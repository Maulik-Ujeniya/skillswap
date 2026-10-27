from datetime import timedelta
from re import escape
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterSession
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from .models import CreditTransaction, Wallet
from .services import confirm_completion
from .tests import CreditFixtures


class SessionWorkflowNavigationTests(CreditFixtures, TestCase):
    def setUp(self):
        self.url = reverse("barters:sessions", args=[self.accepted.pk])
        self.history = reverse("credits:wallet") + "#transaction-history"
        self.client.force_login(self.sender)

    def proposal(self):
        return propose_session(request_id=self.accepted.pk, proposer=self.sender,
                               delivered_skill=self.requested, duration_hours=2,
                               scheduled_for=future_time())

    def completion_action(self, session):
        return 'action="' + reverse("credits:complete", args=[session.pk]) + '"'

    def test_requests_and_chat_link_to_sessions_and_wallet_explains_the_path(self):
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(reverse("barters:my_requests"))
            self.assertContains(response, 'href="' + self.url + '">Sessions &amp; completion</a>')
            self.assertContains(response, "confirm completion and track the credit transfer")
            self.assertContains(response, 'href="' + self.history + '"')
        response = self.client.get(reverse("barters:chat", args=[self.accepted.pk]))
        self.assertRegex(
            response.content.decode(),
            rf'<a\b[^>]*\bhref="{escape(self.url)}"[^>]*>\s*Sessions &amp; completion\b',
        )
        response = self.client.get(reverse("credits:wallet"))
        self.assertContains(response, 'id="transaction-history"')
        self.assertContains(response, "Each participant confirms completion there after its scheduled end time.")

    def test_pending_barter_has_explanation_without_session_link(self):
        pending = self.make_request()
        response = self.client.get(reverse("barters:my_requests"))
        self.assertContains(response, "Sessions become available after a barter request is accepted.")
        self.assertNotContains(response, 'href="' + reverse("barters:sessions", args=[pending.pk]) + '"')

    def test_empty_page_has_working_jump_targets_and_wallet_link(self):
        response = self.client.get(self.url)
        for fragment in ['href="#session-list"', 'id="session-list"', 'id="propose-session"', 'href="' + self.history + '"']:
            self.assertContains(response, fragment)
        self.assertContains(response, "No session proposals yet.")

    def test_pending_proposer_waits_and_other_participant_agrees_not_completes(self):
        proposal = self.proposal()
        confirm = 'action="' + reverse("barters:session_confirm", args=[proposal.pk]) + '"'
        response = self.client.get(self.url)
        self.assertContains(response, "You cannot confirm your own proposal.")
        self.assertNotContains(response, confirm)
        self.assertNotContains(response, self.completion_action(proposal))
        self.client.force_login(self.recipient)
        response = self.client.get(self.url)
        self.assertContains(response, "Confirm proposal")
        self.assertContains(response, confirm)
        self.assertContains(response, "it does not confirm completion or transfer credits")
        self.assertNotContains(response, self.completion_action(proposal))

    def test_expired_proposal_explains_next_action_to_both_participants(self):
        proposal = self.proposal()
        BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=timezone.now() - timedelta(minutes=1))
        confirm = 'action="' + reverse("barters:session_confirm", args=[proposal.pk]) + '"'
        decline = 'action="' + reverse("barters:session_decline", args=[proposal.pk]) + '"'
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertContains(response, "This proposed start time has passed")
            self.assertContains(response, 'href="#propose-session"')
            self.assertNotContains(response, confirm)
            self.assertNotContains(response, self.completion_action(proposal))
            if actor == self.sender:
                self.assertNotContains(response, decline)
                self.assertContains(response, "Only the other participant can decline this proposal.")
            else:
                self.assertContains(response, decline)

    def test_declined_proposal_explains_why_no_completion_is_possible(self):
        proposal = self.proposal()
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="declined")
        response = self.client.get(self.url)
        self.assertContains(response, "it cannot be completed and no credits will transfer")
        self.assertContains(response, "Propose another session")
        self.assertNotContains(response, self.completion_action(proposal))

    def test_confirmed_future_session_shows_end_time_roles_and_zero_progress(self):
        proposal = self.proposal()
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        for actor, role in [(self.sender, "learner"), (self.recipient, "provider")]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertContains(response, "Completion progress: 0 of 2 confirmed.")
            self.assertContains(response, "You are the " + role)
            self.assertContains(response, "The button is unavailable until then.")
            self.assertContains(response, "Confirm session completed")
            self.assertContains(response, timezone.localtime(proposal.ends_at, ZoneInfo("Asia/Kolkata")).strftime("%H:%M") + " Asia/Kolkata")
            self.assertNotContains(response, self.completion_action(proposal))

    def test_ended_session_offers_each_participant_their_own_completion_button(self):
        proposal = self.ended()
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertContains(response, self.completion_action(proposal))
            self.assertContains(response, "if the session took place, confirm your completion below")
            self.assertContains(response, "The other participant must also confirm from their own account.")
            self.assertContains(response, "not transferred yet")

    def test_one_confirmation_shows_waiting_to_actor_and_button_to_other(self):
        # Exercise both provider-first and learner-first flows independently.
        for first, second in [(self.sender, self.recipient), (self.recipient, self.sender)]:
            proposal = self.ended()
            confirm_completion(session_id=proposal.pk, actor=first)
            self.client.force_login(first)
            response = self.client.get(self.url)
            self.assertContains(response, "Completion progress: 1 of 2 confirmed.")
            self.assertContains(response, "Your completion is recorded. Waiting for the other participant.")
            self.assertNotContains(response, self.completion_action(proposal))
            self.assertContains(response, "You cannot confirm again on their behalf.")
            self.client.force_login(second)
            response = self.client.get(self.url)
            self.assertContains(response, self.completion_action(proposal))
        self.assert_balances()

    def test_settled_session_shows_payment_direction_and_history_without_actions(self):
        proposal = self.ended(skill=self.offered)
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        for actor in [self.sender, self.recipient]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertContains(response, "Completion progress: 2 of 2 confirmed.")
            self.assertContains(response, "Credit transfer: complete. 2 credits transferred from recipient to sender")
            self.assertContains(response, "This session cannot transfer credits again.")
            self.assertContains(response, 'href="' + self.history + '"')
            self.assertNotContains(response, self.completion_action(proposal))

    def test_settled_session_stays_complete_with_a_legacy_missing_delivery_reference(self):
        proposal = self.ended(skill=self.offered)
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        # Simulate a pre-protection historical missing FK without deleting a referenced skill.
        BarterSession.objects.filter(pk=proposal.pk).update(delivered_skill=None)
        response = self.client.get(self.url)
        self.assertContains(response, "Credit transfer: complete.")
        self.assertContains(response, '<p class="ss-completion-progress"><strong>Completion progress: 2 of 2 confirmed.</strong></p>', html=True)
        self.assertContains(response, '<p><strong>Next:</strong> <a href="' + reverse("credits:wallet") + '#transaction-history">View your transaction history</a>.</p>', html=True)
        self.assertNotContains(response, "It cannot transfer credits.")
        self.assertNotContains(response, self.completion_action(proposal))

    def test_legacy_confirmed_session_explains_missing_terms_and_new_proposal(self):
        proposal = BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
            scheduled_for=timezone.now() - timedelta(days=1), status="confirmed")
        response = self.client.get(self.url)
        self.assertContains(response, "no complete credit terms")
        self.assertContains(response, "Propose a new session with a skill and duration")
        self.assertContains(response, "Existing session details will stay in your history.")
        self.assertNotContains(response, self.completion_action(proposal))

    def test_insufficient_funds_error_has_recovery_links_and_progress_is_unchanged(self):
        proposal = self.ended(hours=6)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        response = self.client.post(reverse("credits:complete", args=[proposal.pk]))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "insufficient credits", status_code=409)
        self.assertContains(response, 'href="' + self.url + '#session-list"', status_code=409)
        self.assertContains(response, 'href="' + self.history + '"', status_code=409)
        response = self.client.get(self.url)
        self.assertContains(response, "Completion progress: 1 of 2 confirmed.")
        self.assertContains(response, "the last confirmation is not saved")
        self.assertContains(response, self.completion_action(proposal))
        self.assert_balances()

    def test_viewing_progress_does_not_write_completion_or_financial_data(self):
        self.ended()
        models = [BarterSession, Wallet, CreditTransaction]
        before = [list(model.objects.order_by("pk").values()) for model in models]
        for _ in range(2):
            self.client.get(self.url)
            self.client.get(reverse("credits:wallet"))
            self.client.get(reverse("barters:my_requests"))
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])


class SessionPresentationTests(CreditFixtures, TestCase):
    """Presentation-only contracts for the scheduling workspace and existing actions."""

    def setUp(self):
        self.url = reverse("barters:sessions", args=[self.accepted.pk])
        self.client.force_login(self.sender)

    def test_empty_workspace_has_real_count_existing_navigation_and_form_fields(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'class="ss-record-count">0 sessions')
        self.assertContains(response, "No session proposals yet.")
        self.assertContains(response, 'aria-current="page" href="' + self.url + '"')
        for destination in [reverse("barters:my_requests") + f"#barter-{self.accepted.pk}",
                            reverse("barters:chat", args=[self.accepted.pk]),
                            reverse("credits:wallet") + "#transaction-history", "#propose-session", "#session-list"]:
            self.assertContains(response, f'href="{destination}"')
        self.assertContains(response, f'method="post" action="{self.url}"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        for name in ["delivered_skill", "duration_hours", "scheduled_for"]:
            self.assertContains(response, f'name="{name}"', count=1)
            self.assertContains(response, f'for="id_{name}"', count=1)
        self.assertContains(response, "Session date and time (Asia/Kolkata)")
        self.assertContains(response, "Enter the time in Asia/Kolkata.")
        self.assertContains(response, 'min="1" max="8"')
        self.assertEqual(set(response.context["form"].fields["delivered_skill"].queryset), {self.requested, self.offered})

    def test_invalid_proposal_retains_values_labels_errors_and_does_not_write(self):
        before = BarterSession.objects.count()
        response = self.client.post(self.url, {"delivered_skill": self.offered.pk, "duration_hours": "9", "scheduled_for": "2000-01-01T12:00"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context["form"].errors), {"duration_hours", "scheduled_for"})
        self.assertContains(response, 'role="alert"')
        self.assertContains(response, 'aria-invalid="true"')
        self.assertContains(response, 'href="#id_duration_hours"')
        self.assertContains(response, 'value="2000-01-01T12:00"')
        self.assertContains(response, 'value="9"')
        self.assertEqual(response.context["form"]["delivered_skill"].value(), str(self.offered.pk))
        self.assertEqual(BarterSession.objects.count(), before)

    def test_real_states_and_settled_history_have_no_invented_legacy_terms(self):
        from barters.test_scheduling import time_input

        self.client.post(self.url, {"delivered_skill": self.requested.pk, "duration_hours": 1, "scheduled_for": time_input()})
        pending = BarterSession.objects.get()
        complete = self.ended(skill=self.offered)
        confirm_completion(session_id=complete.pk, actor=self.sender)
        confirm_completion(session_id=complete.pk, actor=self.recipient)
        legacy = BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
                                             scheduled_for=timezone.now() - timedelta(days=2), status="confirmed")
        before = [list(model.objects.order_by("pk").values()) for model in [BarterSession, Wallet, CreditTransaction]]
        response = self.client.get(self.url)
        self.assertContains(response, 'class="ss-record-count">3 sessions')
        self.assertContains(response, 'data-state="pending"', count=1)
        self.assertContains(response, 'data-state="completed"', count=1)
        self.assertContains(response, 'data-state="confirmed"', count=1)
        self.assertContains(response, self.offered.title)
        self.assertContains(response, "Provider: sender (earns). Learner: recipient (pays).")
        self.assertContains(response, "No duration, roles or credits have been assumed.")
        self.assertContains(response, "Credit transfer: complete.")
        self.assertContains(response, '<p class="ss-completion-progress"><strong>Completion progress: 2 of 2 confirmed.</strong></p>', html=True)
        self.assertContains(response, '<p><strong>Next:</strong> <a href="' + reverse("credits:wallet") + '#transaction-history">View your transaction history</a>.</p>', html=True)
        self.assertNotContains(response, 'action="' + reverse("credits:complete", args=[complete.pk]) + '"')
        self.assertNotContains(response, 'action="' + reverse("credits:complete", args=[legacy.pk]) + '"')
        self.assertContains(response, f'id="session-{pending.pk}"')
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in [BarterSession, Wallet, CreditTransaction]])

    def test_long_and_html_like_titles_and_usernames_are_escaped(self):
        self.requested.title = '<script>unsafe</script> ' + 'Long skill title ' * 5
        self.requested.save(update_fields=["title"])
        self.recipient.username = 'Member_' + 'x' * 140
        self.recipient.save(update_fields=["username"])
        response = self.client.get(self.url)
        self.assertContains(response, "&lt;script&gt;unsafe&lt;/script&gt;")
        self.assertNotContains(response, "<script>unsafe</script>")
        self.assertContains(response, self.recipient.username)

    def test_scoped_asset_does_not_change_chat_and_guests_or_nonparticipants_are_denied(self):
        response = self.client.get(self.url)
        self.assertContains(response, "/static/css/sessions.css")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertNotContains(self.client.get(reverse("barters:chat", args=[self.accepted.pk])), "/static/css/sessions.css")
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url, {}).status_code, 404)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), reverse("accounts:login") + "?next=" + self.url)
