"""M31 presentation and existing workflow protections; isolated PostgreSQL fixtures."""
from datetime import timedelta
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterSession
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_scheduling import future_time
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SessionWorkflowPolishTests(CreditFixtures, TestCase):
    def setUp(self):
        self.url = reverse("barters:sessions", args=[self.accepted.pk])
        self.client.force_login(self.sender)

    def proposal(self, skill=None):
        return propose_session(request_id=self.accepted.pk, proposer=self.sender,
                               delivered_skill=skill or self.requested,
                               duration_hours=2, scheduled_for=future_time())

    def action(self, name, proposal):
        return reverse(name, args=[proposal.pk])

    def test_proposed_state_and_role_specific_next_actions_in_both_skill_directions(self):
        for skill in (self.requested, self.offered):
            proposal = self.proposal(skill)
            for actor in (self.sender, self.recipient):
                with self.subTest(skill=skill.pk, actor=actor.pk):
                    self.client.force_login(actor)
                    response = self.client.get(self.url)
                    role = "Provider" if actor.pk == proposal.provider_id else "Learner"
                    self.assertContains(response, "Your role: " + role)
                    self.assertContains(response, "Next action · " + role)
                    self.assertContains(response, 'data-state="pending"')
                    self.assertContains(response, "Proposed")
                    self.assertNotContains(response, 'action="' + self.action("credits:complete", proposal) + '"')
                    if actor == self.sender:
                        self.assertContains(response, "Session proposed — waiting for the other participant.")
                        self.assertNotContains(response, 'action="' + self.action("barters:session_confirm", proposal) + '"')
                    else:
                        self.assertContains(response, "Session proposed — your response is needed.")
                        self.assertContains(response, "Confirm proposal — agree to session")
                        self.assertContains(response, 'method="post" action="' + self.action("barters:session_confirm", proposal) + '"')

    def test_confirmed_card_shows_real_terms_timezone_and_no_early_completion_action(self):
        proposal = self.proposal()
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        response = self.client.get(self.url)
        for text in ("Session confirmed — scheduled and awaiting completion.", self.requested.title,
                     "Provider: recipient (earns). Learner: sender (pays).", "Local start:", "Local end",
                     "Display timezone:", "Asia/Kolkata", "2 hours", "2 credits", "The button is unavailable until then."):
            self.assertContains(response, text)
        self.assertNotContains(response, 'action="' + self.action("credits:complete", proposal) + '"')
        before = list(CreditTransaction.objects.values())
        response = self.client.post(self.action("credits:complete", proposal))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "after the scheduled session end time", status_code=409)
        self.assertContains(response, "Review the current session status before trying again.", status_code=409)
        proposal.refresh_from_db()
        self.assertIsNone(proposal.learner_completed_at)
        self.assertEqual(list(CreditTransaction.objects.values()), before)
        self.assert_balances()

    def test_declined_and_expired_proposals_have_honest_explanations(self):
        declined = self.proposal()
        respond_to_session(session_id=declined.pk, actor=self.recipient, status="declined")
        expired = self.proposal()
        BarterSession.objects.filter(pk=expired.pk).update(scheduled_for=timezone.now() - timedelta(hours=1))
        response = self.client.get(self.url)
        self.assertContains(response, "Session declined — this proposal was not accepted.")
        self.assertContains(response, "No credits were transferred for it.")
        self.assertContains(response, "the start time has passed; confirmation is unavailable.")
        for proposal in (declined, expired):
            self.assertNotContains(response, 'action="' + self.action("barters:session_confirm", proposal) + '"')
            self.assertNotContains(response, 'action="' + self.action("credits:complete", proposal) + '"')

    def test_first_confirmation_waits_then_second_settles_once_in_both_role_orders(self):
        for first, second in ((self.sender, self.recipient), (self.recipient, self.sender)):
            proposal = self.ended(skill=self.offered)
            self.client.force_login(first)
            response = self.client.post(self.action("credits:complete", proposal), follow=True)
            self.assertContains(response, "Your completion is recorded. Waiting for the other participant.")
            self.assertContains(response, "completion is in progress; credits have not transferred.")
            self.assertEqual(proposal.credit_transactions.count(), 0)
            self.assertNotContains(response, 'action="' + self.action("credits:complete", proposal) + '"')
            self.client.force_login(second)
            response = self.client.post(self.action("credits:complete", proposal), follow=True)
            self.assertContains(response, "Session completed — both participants confirmed and settlement finished.")
            self.assertContains(response, "Session completed and credits transferred.")
            self.assertContains(response, 'data-state="completed"')
            self.assertEqual(proposal.credit_transactions.count(), 2)
            ledger = list(CreditTransaction.objects.order_by("pk").values())
            balances = list(Wallet.objects.order_by("pk").values())
            response = self.client.post(self.action("credits:complete", proposal))
            self.assertEqual(response.status_code, 409)
            self.assertEqual(list(CreditTransaction.objects.order_by("pk").values()), ledger)
            self.assertEqual(list(Wallet.objects.order_by("pk").values()), balances)
        self.assert_balances(sender=9, recipient=1)

    def test_completion_end_boundary_is_enforced_server_side(self):
        proposal = self.proposal()
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        with patch("django.utils.timezone.now", return_value=proposal.ends_at - timedelta(microseconds=1)):
            self.assertEqual(self.client.post(self.action("credits:complete", proposal)).status_code, 409)
        with patch("django.utils.timezone.now", return_value=proposal.ends_at):
            self.assertEqual(self.client.post(self.action("credits:complete", proposal)).status_code, 302)
        proposal.refresh_from_db()
        self.assertIsNotNone(proposal.learner_completed_at)
        self.assertIsNone(proposal.settled_at)
        self.assertEqual(proposal.credit_transactions.count(), 0)
        self.assert_balances()

    def test_participant_permissions_post_only_and_csrf_are_preserved(self):
        proposal = self.ended()
        for name in ("barters:session_confirm", "barters:session_decline", "credits:complete"):
            self.assertEqual(self.client.get(self.action(name, proposal)).status_code, 405)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.sender)
        self.assertEqual(protected.post(self.action("credits:complete", proposal)).status_code, 403)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        for name in ("barters:session_confirm", "barters:session_decline", "credits:complete"):
            self.assertEqual(self.client.post(self.action(name, proposal)).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.action("credits:complete", proposal)).status_code, 302)
        self.assert_balances()

    def test_legacy_terms_and_settled_missing_skill_reference_remain_truthful(self):
        BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
                                    scheduled_for=timezone.now() - timedelta(days=2), status="confirmed")
        proposal = self.ended(skill=self.offered)
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        # Simulate a pre-protection historical missing FK without deleting a referenced skill.
        BarterSession.objects.filter(pk=proposal.pk).update(delivered_skill=None)
        response = self.client.get(self.url)
        self.assertContains(response, "No duration, roles or credits have been assumed.")
        self.assertContains(response, "Your provider/learner role is not recorded")
        self.assertContains(response, "Session completed — both participants confirmed and settlement finished.")
        self.assertContains(response, "You earned 2 credits for this session.")
        self.assertNotContains(response, 'action="' + self.action("credits:complete", proposal) + '"')

    def test_empty_state_and_reading_have_no_completion_or_wallet_side_effects(self):
        response = self.client.get(self.url)
        self.assertContains(response, "Your partner then confirms or declines.")
        self.assertContains(response, 'href="#propose-session"')
        self.ended()
        models = (BarterSession, Wallet, CreditTransaction)
        before = [list(m.objects.order_by("pk").values()) for m in models]
        for actor in (self.sender, self.recipient):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(before, [list(m.objects.order_by("pk").values()) for m in models])
