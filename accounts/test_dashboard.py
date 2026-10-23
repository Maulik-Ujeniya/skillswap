from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterRequest, BarterSession
from barters.tests import make_skill
from credits.models import Wallet, CreditTransaction
from notifications.models import Notification

User = get_user_model()


class DashboardActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username="dashboard_alice", email="private-alice@example.com")
        cls.bob = User.objects.create_user(username="dashboard_bob", email="private-bob@example.com")
        cls.charlie = User.objects.create_user(username="dashboard_charlie")
        cls.first = make_skill(cls.alice, "Alice first skill")
        cls.second = make_skill(cls.alice, "Alice second skill")
        cls.bob_skill = make_skill(cls.bob, "Bob skill")
        cls.charlie_skill = make_skill(cls.charlie, "Charlie skill")
        cls.incoming_pending = cls.request(cls.bob, cls.alice, cls.first)
        cls.incoming_accepted = cls.request(cls.bob, cls.alice, cls.second, "accepted")
        cls.incoming_rejected = cls.request(cls.charlie, cls.alice, cls.second, "rejected")
        cls.outgoing_pending = cls.request(cls.alice, cls.bob, cls.bob_skill)
        cls.outgoing_accepted = cls.request(cls.alice, cls.charlie, cls.charlie_skill, "accepted")
        cls.unrelated = cls.request(cls.bob, cls.charlie, cls.charlie_skill, "accepted")
        Wallet.objects.filter(user=cls.alice).update(balance=2)
        Wallet.objects.filter(user=cls.bob).update(balance=9)
        for index in range(3):
            Notification.objects.create(recipient=cls.alice, event_type="barter_received", event_key=f"alice:{index}",
                message="Private notification text not for the dashboard", barter=cls.incoming_pending,
                destination=reverse("barters:my_requests") + f"#barter-{cls.incoming_pending.pk}",
                is_read=index == 2, read_at=timezone.now() if index == 2 else None)
        Notification.objects.create(recipient=cls.bob, event_type="barter_received", event_key="bob:1",
            message="Bob private notification", barter=cls.outgoing_pending,
            destination=reverse("barters:my_requests") + f"#barter-{cls.outgoing_pending.pk}")

    @classmethod
    def request(cls, sender, recipient, skill, status="pending"):
        return BarterRequest.objects.create(sender=sender, recipient=recipient, requested_skill=skill,
                                            message="Private barter description", status=status)

    def setUp(self):
        self.url = reverse("accounts:dashboard")
        self.client.force_login(self.alice)

    def session(self, barter=None, **overrides):
        barter = barter or self.incoming_accepted
        return BarterSession.objects.create(**{
            "barter_request": barter, "proposed_by_id": barter.sender_id,
            "scheduled_for": timezone.now() + timedelta(days=3), "status": "confirmed",
            "delivered_skill_id": barter.requested_skill_id, "skill_title": "Your confirmed lesson",
            "provider_id": barter.recipient_id, "learner_id": barter.sender_id, "duration_hours": 2,
            **overrides,
        })

    def test_anonymous_requires_login_and_authenticated_page_is_not_cached(self):
        guest = Client()
        self.assertRedirects(guest.get(self.url), reverse("accounts:login") + "?next=" + self.url)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/dashboard.html")
        self.assertContains(response, "Hello, dashboard_alice.")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_counts_and_balance_are_from_current_user_records(self):
        response = self.client.get(self.url)
        self.assertEqual(response.context["skill_count"], 2)
        self.assertEqual(response.context["barter_counts"], {
            "incoming": 3, "incoming_pending": 1, "outgoing": 2, "outgoing_pending": 1,
        })
        self.assertEqual(response.context["wallet_balance"], 2)
        self.assertEqual(int(str(response.context["notification_unread_count"])), 2)
        self.assertContains(response, "Your wallet: 2 credits")
        self.assertContains(response, "2 unread")
        self.assertContains(response, "review your pending incoming requests")

    def test_second_account_has_distinct_activity_and_ignores_identity_parameters(self):
        alice_session = self.session(barter=self.outgoing_accepted, skill_title="Alice and Charlie private lesson")
        self.client.force_login(self.bob)
        response = self.client.get(self.url, {"user": self.alice.pk, "recipient": self.alice.pk, "owner": self.alice.pk})
        self.assertEqual(response.context["skill_count"], 1)
        self.assertEqual(response.context["wallet_balance"], 9)
        self.assertEqual(response.context["barter_counts"], {
            "incoming": 1, "incoming_pending": 1, "outgoing": 3, "outgoing_pending": 1,
        })
        self.assertContains(response, "1 unread")
        self.assertNotContains(response, alice_session.skill_title)
        self.assertNotContains(response, self.alice.email)
        self.assertNotContains(response, self.bob.email)

    def test_no_unrelated_private_sessions_messages_or_notifications_leak(self):
        unrelated_session = self.session(barter=self.unrelated, skill_title="Unrelated private lesson")
        response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_session_count"], 0)
        for private in [unrelated_session.skill_title, "Private barter description", "Private notification text", "Bob private notification"]:
            self.assertNotContains(response, private)
        self.assertNotContains(response, 'href="' + reverse("barters:sessions", args=[self.unrelated.pk]) + f'#session-{unrelated_session.pk}"')

    def test_both_participants_see_shared_upcoming_session_and_direct_workflow_link(self):
        session = self.session()
        link = reverse("barters:sessions", args=[self.incoming_accepted.pk]) + f"#session-{session.pk}"
        for actor, partner in [(self.alice, self.bob), (self.bob, self.alice)]:
            self.client.force_login(actor)
            response = self.client.get(self.url)
            self.assertEqual(response.context["upcoming_session_count"], 1)
            self.assertEqual(response.context["upcoming_sessions"], [session])
            self.assertContains(response, 'href="' + link + '"')
            self.assertContains(response, "With " + partner.username)
            self.assertContains(response, "Duration: 2 hours")
            self.assertContains(response, "Times are shown in UTC.")

    def test_pending_declined_started_and_settled_sessions_are_not_upcoming(self):
        now = timezone.now()
        for status in ["pending", "declined"]:
            self.session(status=status, skill_title="Excluded " + status)
        self.session(scheduled_for=now - timedelta(minutes=1), skill_title="Already started")
        self.session(scheduled_for=now - timedelta(days=1), skill_title="Past confirmed")
        # A shifted clock or malformed legacy future timestamp must not revive a settled session.
        self.session(settled_at=now, provider_completed_at=now, learner_completed_at=now, skill_title="Already settled")
        visible = self.session(skill_title="Visible upcoming")
        response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_sessions"], [visible])
        self.assertEqual(response.context["upcoming_session_count"], 1)
        for title in ["Excluded pending", "Excluded declined", "Already started", "Past confirmed", "Already settled"]:
            self.assertNotContains(response, title)

    def test_nonaccepted_barter_sessions_are_hidden_even_if_confirmed(self):
        for barter in [self.incoming_pending, self.incoming_rejected]:
            self.session(barter=barter)
        cancelled = self.request(self.alice, self.bob, self.bob_skill, status="cancelled")
        self.session(barter=cancelled)
        response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_session_count"], 0)

    def test_session_preview_is_earliest_first_stable_limited_and_count_is_not_limited(self):
        now = timezone.now()
        sessions = [self.session(scheduled_for=now + timedelta(days=days)) for days in [5, 1, 3, 1, 8]]
        response = self.client.get(self.url)
        expected = sorted(sessions, key=lambda item: (item.scheduled_for, item.pk))[:3]
        self.assertEqual(response.context["upcoming_sessions"], expected)
        self.assertEqual(response.context["upcoming_session_count"], 5)
        self.assertContains(response, "Showing the next 3 of 5.")

    def test_legacy_confirmed_session_uses_skill_title_without_inventing_terms(self):
        session = BarterSession.objects.create(barter_request=self.incoming_accepted, proposed_by=self.bob,
            scheduled_for=timezone.now() + timedelta(days=2), status="confirmed")
        response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_sessions"], [session])
        self.assertContains(response, self.second.title)
        self.assertContains(response, "no duration or credit terms recorded")
        self.assertNotContains(response, "Duration: 1 hour")

    def test_time_boundary_excludes_session_already_starting(self):
        now = timezone.now().replace(microsecond=0)
        self.session(scheduled_for=now)
        visible = self.session(scheduled_for=now + timedelta(seconds=1))
        with patch("accounts.views.timezone.now", return_value=now):
            response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_sessions"], [visible])

    def test_incomplete_terms_do_not_claim_completion_is_available(self):
        session = self.session(delivered_skill_id=None)
        response = self.client.get(self.url)
        self.assertEqual(response.context["upcoming_sessions"], [session])
        self.assertContains(response, "credit terms are no longer complete")
        self.assertNotContains(response, "Completion is available after the scheduled end time.")

    def test_existing_navigation_links_and_primary_actions(self):
        response = self.client.get(self.url)
        for route in ["skills:my_skills", "barters:my_requests", "notifications:inbox", "accounts:profile", "accounts:profile_edit"]:
            self.assertContains(response, 'href="' + reverse(route) + '"')
        self.assertContains(response, 'href="' + reverse("credits:wallet") + '#transaction-history"')
        self.assertContains(response, '<a class="btn btn-primary" href="' + reverse("skills:list") + '">Explore Skills</a>', html=True)
        self.assertContains(response, '<a class="btn btn-outline-primary" href="' + reverse("skills:add") + '">Add Skill</a>', html=True)

    def test_counts_update_after_reading_notification_and_wallet_change(self):
        item = Notification.objects.filter(recipient=self.alice, is_read=False).first()
        self.client.post(reverse("notifications:read", args=[item.pk]))
        Wallet.objects.filter(user=self.alice).update(balance=0)
        response = self.client.get(self.url)
        self.assertContains(response, "1 unread")
        self.assertContains(response, 'aria-label="1 unread notifications"')
        self.assertContains(response, "Your wallet: 0 credits")
        self.assertContains(response, "Your balance is zero.")

    def test_dashboard_reads_do_not_change_any_user_activity(self):
        self.session()
        models = [User, BarterRequest, BarterSession, Wallet, CreditTransaction, Notification]
        before = [list(model.objects.order_by("pk").values()) for model in models]
        for _ in range(2):
            self.client.get(self.url)
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])

    def test_query_count_is_bounded_with_multiple_sessions_and_one_notification_count(self):
        for index in range(8):
            self.session(skill_title=f"Session {index}")
        # Auth/session (2), requests (1), skills (1), wallet (1),
        # session count and preview (2), shared navbar/dashboard unread count (1).
        with self.assertNumQueries(8), CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url)
        self.assertEqual(len(response.context["upcoming_sessions"]), 3)
        notification_queries = [q["sql"] for q in queries if '"notifications_notification"' in q["sql"]]
        self.assertEqual(len(notification_queries), 1)

    def test_escaped_session_title_and_username(self):
        self.session(skill_title="<script>private-session</script>")
        response = self.client.get(self.url)
        self.assertContains(response, "&lt;script&gt;private-session&lt;/script&gt;")
        self.assertNotContains(response, "<script>private-session</script>")


class DashboardEmptyStateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="empty_dashboard")
        self.client.force_login(self.user)
        self.url = reverse("accounts:dashboard")

    def test_new_account_has_accurate_zero_counts_and_real_welcome_balance(self):
        response = self.client.get(self.url)
        self.assertEqual(response.context["skill_count"], 0)
        self.assertEqual(response.context["barter_counts"], {"incoming": 0, "incoming_pending": 0, "outgoing": 0, "outgoing_pending": 0})
        self.assertEqual(response.context["upcoming_session_count"], 0)
        self.assertEqual(response.context["wallet_balance"], 5)
        for text in ["haven't listed a skill yet", "No barter requests yet.", "No upcoming confirmed sessions.", "No unread notifications.", "Your wallet: 5 credits"]:
            self.assertContains(response, text)

    def test_missing_wallet_is_reported_without_creating_or_faking_credits(self):
        Wallet.objects.filter(user=self.user).delete()
        response = self.client.get(self.url)
        self.assertIsNone(response.context["wallet_balance"])
        self.assertContains(response, "Your wallet is unavailable.")
        self.assertNotContains(response, "Your wallet: 0 credits")
        self.assertFalse(Wallet.objects.filter(user=self.user).exists())

    def test_outgoing_only_pending_state_does_not_claim_incoming_requests(self):
        other = User.objects.create_user(username="other_dashboard")
        skill = make_skill(other)
        BarterRequest.objects.create(sender=self.user, recipient=other, requested_skill=skill, message="Please teach me")
        response = self.client.get(self.url)
        self.assertContains(response, "Waiting for the other participants to respond to your outgoing requests.")
        self.assertNotContains(response, "review your pending incoming requests")

    def test_final_requests_without_pending_have_workflow_guidance(self):
        other = User.objects.create_user(username="finished_request")
        skill = make_skill(other)
        barter = BarterRequest.objects.create(sender=self.user, recipient=other, requested_skill=skill, message="Final request", status="accepted")
        for status in ["accepted", "rejected", "cancelled"]:
            BarterRequest.objects.filter(pk=barter.pk).update(status=status)
            with self.subTest(status=status):
                self.assertContains(self.client.get(self.url), "No pending requests. Explore skills, or open an accepted barter")
