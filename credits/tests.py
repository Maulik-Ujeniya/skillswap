from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from importlib import import_module
from threading import Barrier
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Sum
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from accounts.tests import registration_data
from barters.models import BarterRequest, BarterSession
from barters.scheduling_forms import SessionProposalForm
from barters.scheduling_services import propose_session, respond_to_session
from barters.test_chat import AcceptedBarterFixtures
from barters.test_scheduling import future_time, time_input
from barters.tests import make_skill
from .models import CreditTransaction, Wallet
from .services import award_welcome_credits, confirm_completion

User = get_user_model()


def ended_session(barter, proposer, skill, hours=2):
    proposal = propose_session(request_id=barter.pk, proposer=proposer, delivered_skill=skill,
                               duration_hours=hours, scheduled_for=future_time())
    other = barter.recipient if proposer.pk == barter.sender_id else barter.sender
    respond_to_session(session_id=proposal.pk, actor=other, status="confirmed")
    # Simulate elapsed time without waiting in tests.
    BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=timezone.now() - timedelta(hours=hours + 1))
    proposal.refresh_from_db()
    return proposal


class CreditFixtures(AcceptedBarterFixtures):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.accepted.offered_skill = cls.offered
        cls.accepted.save(update_fields=["offered_skill"])

    def ended(self, skill=None, hours=2):
        return ended_session(self.accepted, self.sender, skill or self.requested, hours)

    def assert_balances(self, sender=5, recipient=5):
        self.assertEqual(Wallet.objects.get(user=self.sender).balance, sender)
        self.assertEqual(Wallet.objects.get(user=self.recipient).balance, recipient)
        for wallet in Wallet.objects.all():
            self.assertEqual(wallet.balance, wallet.transactions.aggregate(total=Sum("amount"))["total"])


class WelcomeTests(TestCase):
    def test_registration_awards_five_credits_and_one_record(self):
        self.assertEqual(self.client.post(reverse("accounts:register"), registration_data()).status_code, 302)
        user = User.objects.get(username="newmember")
        self.assertEqual(user.wallet.balance, 5)
        entry = user.wallet.transactions.get()
        self.assertEqual((entry.amount, entry.kind, entry.session_id), (5, "welcome", None))

    def test_saving_user_and_retrying_grant_do_not_repeat_award(self):
        user = User.objects.create_user(username="once")
        user.first_name = "Changed"
        user.save()
        award_welcome_credits(user.pk)
        award_welcome_credits(user.pk)
        self.assertEqual(Wallet.objects.get(user=user).balance, 5)
        self.assertEqual(CreditTransaction.objects.count(), 1)

    def test_failed_registration_creates_no_wallet(self):
        self.client.post(reverse("accounts:register"), registration_data(password2="different"))
        self.assertFalse(Wallet.objects.exists())

    def test_registration_transaction_rolls_back_grant_on_failure(self):
        with self.assertRaises(RuntimeError), transaction.atomic():
            User.objects.create_user(username="rollback")
            raise RuntimeError("Cancel signup")
        self.assertFalse(Wallet.objects.exists())
        self.assertFalse(CreditTransaction.objects.exists())

    def test_database_prevents_negative_balance_and_duplicate_welcome(self):
        user = User.objects.create_user(username="constraints")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Wallet.objects.filter(user=user).update(balance=-1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CreditTransaction.objects.create(wallet=user.wallet, kind="welcome", amount=5)
        self.assertEqual(Wallet.objects.get(user=user).balance, 5)


class SessionTermsTests(CreditFixtures, TestCase):
    def test_both_skill_directions_derive_correct_roles(self):
        for skill, provider, learner in [(self.requested, self.recipient, self.sender), (self.offered, self.sender, self.recipient)]:
            with self.subTest(skill=skill.pk):
                proposal = propose_session(request_id=self.accepted.pk, proposer=self.recipient,
                    delivered_skill=skill, duration_hours=3, scheduled_for=future_time())
                self.assertEqual((proposal.provider, proposal.learner, proposal.skill_title), (provider, learner, skill.title))
                self.assertEqual(proposal.duration_hours, 3)
                proposal.full_clean()

    def test_form_only_allows_barter_skills_and_whole_hours(self):
        data = {"scheduled_for": time_input(), "delivered_skill": self.requested.pk, "duration_hours": 1}
        form = SessionProposalForm(data=data, barter=self.accepted)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(set(form.fields["delivered_skill"].queryset), {self.requested, self.offered})
        for key, value in [("duration_hours", 0), ("duration_hours", 9), ("duration_hours", "1.5"),
                           ("duration_hours", ""), ("delivered_skill", self.unowned.pk), ("delivered_skill", "")]:
            with self.subTest(key=key, value=value):
                invalid = SessionProposalForm(data={**data, key: value}, barter=self.accepted)
                self.assertFalse(invalid.is_valid())
                self.assertIn(key, invalid.errors)

    def test_service_rejects_wrong_skill_and_invalid_hours(self):
        another = make_skill(self.sender, "Not offered in this barter")
        for skill in [self.unowned, another]:
            with self.assertRaises(ValidationError):
                propose_session(request_id=self.accepted.pk, proposer=self.sender,
                    delivered_skill=skill, duration_hours=1, scheduled_for=future_time())
        for hours in [0, 9, 1.5, True, "2", None]:
            with self.assertRaises(ValidationError):
                propose_session(request_id=self.accepted.pk, proposer=self.sender,
                    delivered_skill=self.requested, duration_hours=hours, scheduled_for=future_time())
        self.assertFalse(BarterSession.objects.exists())

    def test_post_cannot_forge_provider_learner_or_completion(self):
        self.client.force_login(self.recipient)
        response = self.client.post(reverse("barters:sessions", args=[self.accepted.pk]), {
            "scheduled_for": time_input(), "delivered_skill": self.offered.pk, "duration_hours": 3,
            "provider": self.stranger.pk, "learner": self.stranger.pk,
            "provider_completed_at": timezone.now(), "settled_at": timezone.now(),
        })
        self.assertEqual(response.status_code, 302)
        proposal = BarterSession.objects.get()
        self.assertEqual((proposal.provider, proposal.learner), (self.sender, self.recipient))
        self.assertIsNone(proposal.provider_completed_at)
        self.assertIsNone(proposal.settled_at)

    def test_agreed_terms_cannot_be_edited(self):
        proposal = self.ended()
        for field, value in [("duration_hours", 7), ("provider", self.sender), ("learner", self.recipient),
                             ("delivered_skill", self.offered), ("skill_title", "Different")]:
            proposal.refresh_from_db()
            setattr(proposal, field, value)
            with self.assertRaises(ValidationError):
                proposal.full_clean()

    def test_database_rejects_invalid_duration_and_identical_roles(self):
        proposal = self.ended()
        for changes in [{"duration_hours": 0}, {"duration_hours": 9}, {"learner_id": proposal.provider_id}]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                BarterSession.objects.filter(pk=proposal.pk).update(**changes)


class CompletionTests(CreditFixtures, TestCase):
    def test_only_two_confirmations_transfer_exact_hours(self):
        proposal = self.ended(hours=2)
        first = confirm_completion(session_id=proposal.pk, actor=self.recipient)
        self.assertIsNone(first.settled_at)
        self.assert_balances()
        final = confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assertIsNotNone(final.settled_at)
        self.assert_balances(sender=3, recipient=7)
        self.assertEqual(list(final.credit_transactions.order_by("amount").values_list("amount", flat=True)), [-2, 2])

    def test_offered_skill_reverses_who_pays(self):
        proposal = self.ended(skill=self.offered, hours=3)
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        self.assert_balances(sender=8, recipient=2)

    def test_repeated_confirmation_and_completed_session_are_rejected(self):
        proposal = self.ended()
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        for actor in [self.sender, self.recipient]:
            with self.assertRaises(ValidationError):
                confirm_completion(session_id=proposal.pk, actor=actor)
        self.assertEqual(proposal.credit_transactions.count(), 2)
        self.assert_balances(sender=3, recipient=7)

    def test_insufficient_funds_roll_back_second_confirmation_and_allow_retry(self):
        proposal = self.ended(hours=6)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        with self.assertRaisesMessage(ValidationError, "insufficient credits"):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        proposal.refresh_from_db()
        self.assertIsNone(proposal.learner_completed_at)
        self.assertIsNone(proposal.settled_at)
        self.assertFalse(proposal.credit_transactions.exists())
        self.assert_balances()
        earning = self.ended(skill=self.offered, hours=1)
        confirm_completion(session_id=earning.pk, actor=self.sender)
        confirm_completion(session_id=earning.pk, actor=self.recipient)
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assert_balances(sender=0, recipient=10)

    def test_early_unagreed_declined_and_nonaccepted_sessions_cannot_transfer(self):
        proposal = propose_session(request_id=self.accepted.pk, proposer=self.sender,
            delivered_skill=self.requested, duration_hours=2, scheduled_for=future_time())
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        respond_to_session(session_id=proposal.pk, actor=self.recipient, status="confirmed")
        with self.assertRaisesMessage(ValidationError, "end time"):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        BarterSession.objects.filter(pk=proposal.pk).update(scheduled_for=timezone.now() - timedelta(hours=1))
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        BarterSession.objects.filter(pk=proposal.pk).update(status="declined", scheduled_for=timezone.now() - timedelta(hours=3))
        with self.assertRaises(ValidationError):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        BarterRequest.objects.filter(pk=self.accepted.pk).update(status="cancelled")
        with self.assertRaises(PermissionDenied):
            confirm_completion(session_id=proposal.pk, actor=self.sender)
        self.assert_balances()

    def test_legacy_session_remains_visible_but_cannot_transfer(self):
        legacy = BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
            scheduled_for=timezone.now() - timedelta(days=1), status="confirmed")
        with self.assertRaisesMessage(ValidationError, "no complete credit terms"):
            confirm_completion(session_id=legacy.pk, actor=self.sender)
        self.client.force_login(self.sender)
        self.assertContains(self.client.get(reverse("barters:sessions", args=[self.accepted.pk])), "cannot transfer credits")
        legacy.refresh_from_db()
        self.assertIsNone(legacy.duration_hours)
        self.assert_balances()

    def test_unrelated_user_cannot_complete_even_as_superuser(self):
        proposal = self.ended()
        self.stranger.is_superuser = self.stranger.is_staff = True
        self.stranger.save()
        with self.assertRaises(PermissionDenied):
            confirm_completion(session_id=proposal.pk, actor=self.stranger)
        self.client.force_login(self.stranger)
        self.assertEqual(self.client.post(reverse("credits:complete", args=[proposal.pk])).status_code, 404)
        self.assert_balances()

    def test_ledger_failure_rolls_back_balances_and_completion(self):
        proposal = self.ended()
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        with patch("credits.services.CreditTransaction.objects.bulk_create", side_effect=IntegrityError("ledger failed")):
            with self.assertRaises(IntegrityError):
                confirm_completion(session_id=proposal.pk, actor=self.recipient)
        proposal.refresh_from_db()
        self.assertIsNone(proposal.provider_completed_at)
        self.assertIsNone(proposal.settled_at)
        self.assert_balances()

    def test_database_prevents_duplicate_session_entries(self):
        proposal = self.ended()
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CreditTransaction.objects.create(wallet=self.recipient.wallet, session=proposal, kind="earned", amount=2)
        self.assert_balances(sender=3, recipient=7)

    def test_deleting_barter_keeps_ledger_and_balances(self):
        proposal = self.ended()
        confirm_completion(session_id=proposal.pk, actor=self.sender)
        confirm_completion(session_id=proposal.pk, actor=self.recipient)
        self.accepted.delete()
        self.assertFalse(BarterSession.objects.exists())
        self.assertEqual(CreditTransaction.objects.filter(kind__in=["earned", "spent"], session__isnull=True).count(), 2)
        self.assert_balances(sender=3, recipient=7)


class CreditPageTests(CreditFixtures, TestCase):
    def test_wallet_requires_login_and_only_shows_current_user_history(self):
        url = reverse("credits:wallet")
        self.assertEqual(self.client.get(url).status_code, 302)
        CreditTransaction.objects.filter(wallet=self.stranger.wallet).update(description="Private stranger transaction")
        self.client.force_login(self.sender)
        response = self.client.get(url, {"user": self.stranger.pk, "wallet": self.stranger.wallet.pk})
        self.assertContains(response, "5 credits")
        self.assertContains(response, "Welcome credits")
        self.assertNotContains(response, "Private stranger transaction")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(self.client.post(url, {"balance": 500}).status_code, 405)
        self.assertContains(self.client.get(reverse("accounts:dashboard")), "Your wallet: 5 credits")

    def test_history_escapes_text_and_handles_invalid_page(self):
        CreditTransaction.objects.filter(wallet=self.sender.wallet).update(description="<script>unsafe</script>")
        self.client.force_login(self.sender)
        response = self.client.get(reverse("credits:wallet"), {"page": "not-a-page"})
        self.assertContains(response, "&lt;script&gt;unsafe&lt;/script&gt;")
        self.assertNotContains(response, "<script>unsafe</script>")

    def test_completion_requires_post_csrf_and_authentication(self):
        proposal = self.ended()
        url = reverse("credits:complete", args=[proposal.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.sender)
        self.assertEqual(secure.get(url).status_code, 405)
        self.assertEqual(secure.post(url).status_code, 403)
        secure.get(reverse("barters:sessions", args=[self.accepted.pk]))
        self.assertEqual(secure.post(url, {"csrfmiddlewaretoken": secure.cookies["csrftoken"].value}).status_code, 302)
        proposal.refresh_from_db()
        self.assertIsNotNone(proposal.learner_completed_at)
        self.assert_balances()

    def test_completion_controls_and_messages_follow_actual_state(self):
        proposal = self.ended()
        url = reverse("barters:sessions", args=[self.accepted.pk])
        complete = reverse("credits:complete", args=[proposal.pk])
        self.client.force_login(self.sender)
        self.assertContains(self.client.get(url), 'action="' + complete + '"')
        response = self.client.post(complete, {"amount": 999, "provider": self.stranger.pk}, follow=True)
        self.assertContains(response, "Your completion is recorded.")
        self.assertNotContains(response, 'action="' + complete + '"')
        self.client.force_login(self.recipient)
        response = self.client.post(complete, follow=True)
        self.assertContains(response, "Session completed and credits transferred.")
        self.assertNotContains(response, 'action="' + complete + '"')
        self.assertEqual(self.client.post(complete).status_code, 409)
        self.assert_balances(sender=3, recipient=7)

    def test_session_page_explains_terms_before_agreement(self):
        proposal = self.ended(skill=self.offered, hours=3)
        self.client.force_login(self.sender)
        response = self.client.get(reverse("barters:sessions", args=[self.accepted.pk]))
        self.assertContains(response, "Provider: sender (earns). Learner: recipient (pays).")
        self.assertContains(response, "3 hours")
        self.assertContains(response, "3 credits")
        self.assertContains(response, self.offered.title)


class CreditsMigrationTests(TransactionTestCase):
    def test_backfill_is_once_only_preserves_accounts_and_legacy_sessions(self):
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        executor.migrate([("credits", None), ("barters", "0003_bartersession")])
        try:
            state = MigrationExecutor(connection).loader.project_state([("barters", "0003_bartersession")]).apps
            OldUser = state.get_model("auth", "User")
            OldSkill = state.get_model("skills", "SkillListing")
            OldBarter = state.get_model("barters", "BarterRequest")
            OldSession = state.get_model("barters", "BarterSession")
            learner = OldUser.objects.create(username="legacy_learner", password="preserve-hash")
            provider = OldUser.objects.create(username="legacy_provider")
            skill = OldSkill.objects.create(owner_id=provider.pk, title="Legacy lesson", category="technology", description="Existing lesson", proficiency_level="advanced", availability_status="available")
            barter = OldBarter.objects.create(sender_id=learner.pk, recipient_id=provider.pk, requested_skill_id=skill.pk, message="Preserve", status="accepted")
            session = OldSession.objects.create(barter_request_id=barter.pk, proposed_by_id=learner.pk, scheduled_for=timezone.now() - timedelta(days=2), status="confirmed")
            old_values = OldSession.objects.filter(pk=session.pk).values().get()
            MigrationExecutor(connection).migrate(leaves)
            self.assertEqual(Wallet.objects.count(), 2)
            self.assertEqual(list(Wallet.objects.values_list("balance", flat=True)), [5, 5])
            self.assertEqual(CreditTransaction.objects.filter(kind="welcome").count(), 2)
            self.assertEqual(User.objects.get(pk=learner.pk).password, "preserve-hash")
            current = BarterSession.objects.get(pk=session.pk)
            self.assertFalse(current.has_credit_terms)
            self.assertEqual(BarterSession.objects.filter(pk=current.pk).values(*old_values.keys()).get(), old_values)
            migration = import_module("credits.migrations.0002_welcome_credits")
            with connection.schema_editor() as editor:
                migration.grant_existing_users(apps, editor)
            self.assertEqual(CreditTransaction.objects.count(), 2)
            self.assertEqual(list(Wallet.objects.values_list("balance", flat=True)), [5, 5])
        finally:
            MigrationExecutor(connection).migrate(leaves)


class CreditConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.learner = User.objects.create_user(username="concurrent_learner")
        self.provider = User.objects.create_user(username="concurrent_provider")
        self.skill = make_skill(self.provider)
        self.barter = BarterRequest.objects.create(sender=self.learner, recipient=self.provider,
            requested_skill=self.skill, message="Concurrency", status="accepted")

    def race(self, calls):
        barrier = Barrier(len(calls))

        def run(call):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                try:
                    call()
                    return "ok"
                except ValidationError:
                    return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(calls)) as executor:
            return list(executor.map(run, calls))

    def test_simultaneous_participant_confirmations_settle_once(self):
        session = ended_session(self.barter, self.learner, self.skill)
        results = self.race([
            lambda: confirm_completion(session_id=session.pk, actor=self.learner),
            lambda: confirm_completion(session_id=session.pk, actor=self.provider),
        ])
        self.assertEqual(results, ["ok", "ok"])
        self.assertEqual(session.credit_transactions.count(), 2)
        self.assertEqual(Wallet.objects.get(user=self.learner).balance, 3)

    def test_duplicate_final_confirmation_transfers_only_once(self):
        session = ended_session(self.barter, self.learner, self.skill)
        confirm_completion(session_id=session.pk, actor=self.provider)
        call = lambda: confirm_completion(session_id=session.pk, actor=self.learner)
        self.assertEqual(sorted(self.race([call, call])), ["ok", "rejected"])
        self.assertEqual(session.credit_transactions.count(), 2)

    def test_competing_sessions_cannot_overdraw_same_wallet(self):
        sessions = [ended_session(self.barter, self.learner, self.skill, 4) for _ in range(2)]
        for session in sessions:
            confirm_completion(session_id=session.pk, actor=self.provider)
        self.assertEqual(sorted(self.race([
            lambda: confirm_completion(session_id=sessions[0].pk, actor=self.learner),
            lambda: confirm_completion(session_id=sessions[1].pk, actor=self.learner),
        ])), ["ok", "rejected"])
        self.assertEqual(Wallet.objects.get(user=self.learner).balance, 1)
        self.assertEqual(Wallet.objects.get(user=self.provider).balance, 9)
        self.assertEqual(BarterSession.objects.filter(settled_at__isnull=False).count(), 1)

    def test_concurrent_welcome_retries_never_grant_twice(self):
        call = lambda: award_welcome_credits(self.learner.pk)
        self.assertEqual(self.race([call, call]), ["ok", "ok"])
        self.assertEqual(Wallet.objects.get(user=self.learner).balance, 5)
        self.assertEqual(CreditTransaction.objects.filter(wallet__user=self.learner).count(), 1)
