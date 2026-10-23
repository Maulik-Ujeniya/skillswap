from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from barters.models import BarterRequest, BarterSession
from barters.services import send_barter_message
from barters.tests import make_skill
from credits.models import CreditTransaction, Wallet
from notifications.models import Notification
from reviews.tests import ReviewFixtures
from skills.models import SkillListing
from .management_registry import SECTIONS

User = get_user_model()


class ManagementWebsiteTests(ReviewFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.root = User.objects.create_superuser(username="management_root", email="management@example.com")
        cls.staff = User.objects.create_user(username="management_staff", is_staff=True)

    def setUp(self):
        self.client.force_login(self.root)

    def url(self, key=None, obj=None, action=False):
        if key is None:
            return reverse("management:overview")
        if obj is None:
            return reverse("management:list", args=[key])
        return reverse("management:action" if action else "management:detail", args=[key, obj.pk])

    def grant(self, *names):
        for name in names:
            app, code = name.split(".")
            self.staff.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=code))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_login(self.staff)

    def action(self, key, obj, action, client=None, **values):
        return (client or self.client).post(self.url(key, obj, True), {"action": action, "confirm": "on", **values})

    def test_anonymous_all_management_pages_require_login(self):
        self.client.logout()
        for url in [self.url(), self.url("skills"), self.url("skills", self.requested)]:
            response = self.client.get(url)
            self.assertRedirects(response, reverse("accounts:login") + "?next=" + url, fetch_redirect_response=False)
        self.assertEqual(self.action("skills", self.requested, "hide").status_code, 302)

    def test_normal_and_inactive_users_cannot_enter_management(self):
        self.client.force_login(self.sender)
        for url in [self.url(), self.url("users"), self.url("skills", self.requested)]:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.action("skills", self.requested, "hide").status_code, 403)
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url()).status_code, 302)

    def test_staff_requires_explicit_permissions_and_dashboard_does_not_leak_counts(self):
        self.client.force_login(self.staff)
        response = self.client.get(self.url())
        self.assertEqual(response.context["cards"], [])
        self.assertContains(response, "No management permissions assigned")
        for section in SECTIONS:
            with self.subTest(section=section.key):
                self.assertEqual(self.client.get(self.url(section.key)).status_code, 403)
        self.grant("skills.view_skilllisting")
        response = self.client.get(self.url())
        self.assertEqual([c["section"].key for c in response.context["cards"]], ["skills"])
        self.assertEqual(response.context["recent"], [])
        self.assertFalse(response.context["can_view_sessions"])
        self.assertEqual(self.client.get(self.url("skills")).status_code, 200)
        self.assertEqual(self.client.get(self.url("skills", self.requested)).status_code, 200)
        self.assertEqual(self.client.get(self.url("users", self.sender)).status_code, 403)
        self.assertNotContains(self.client.get(self.url("skills", self.requested)), self.url("users", self.recipient))

    def test_superuser_all_lists_and_details_use_separate_management_templates(self):
        session = self.settled()
        review = self.submit(session)
        objects = {"users": self.sender, "profiles": self.sender.profile, "skills": self.requested,
                   "barters": self.accepted, "sessions": session, "wallets": self.sender.wallet,
                   "transactions": CreditTransaction.objects.first(), "reviews": review,
                   "notifications": Notification.objects.first()}
        for key, obj in objects.items():
            with self.subTest(section=key):
                response = self.client.get(self.url(key))
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "management/base.html")
                self.assertTemplateNotUsed(response, "admin/base.html")
                self.assertEqual(self.client.get(self.url(key, obj)).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)

    def test_overview_counts_are_real_database_totals(self):
        response = self.client.get(self.url())
        counts = {c["section"].key: c["count"] for c in response.context["cards"]}
        for section in SECTIONS:
            self.assertEqual(counts[section.key], section.model.objects.count())
        self.assertContains(response, "Live database records")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_search_combined_filters_and_ordering(self):
        hidden = make_skill(self.recipient, "Python hidden lesson")
        SkillListing.objects.filter(pk=hidden.pk).update(is_hidden=True)
        response = self.client.get(self.url("skills"), {"q": "PYTHON", "visibility": "hidden", "category": "technology", "proficiency_level": "advanced"})
        self.assertEqual(list(response.context["page"]), [hidden])
        self.assertContains(response, 'value="PYTHON"')
        self.assertContains(response, 'value="hidden" selected')
        self.assertEqual(list(self.client.get(self.url("skills")).context["page"])[0], hidden)
        self.assertEqual(list(self.client.get(self.url("skills"), {"q": str(hidden.pk)}).context["page"]), [hidden])

    def test_each_section_filters_and_search_are_available(self):
        for section in SECTIONS:
            for key, _, choices in section.filters:
                with self.subTest(section=section.key, filter=key):
                    response = self.client.get(self.url(section.key), {key: choices[0][0]})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("q", response.context["filter_form"].fields)
                    self.assertIn(key, response.context["filter_form"].fields)
        response = self.client.get(self.url("users"), {"q": self.staff.username, "role": "staff", "active": "active"})
        self.assertEqual(list(response.context["page"]), [self.staff])

    def test_invalid_filters_overlong_search_and_unknown_lookups_cannot_access_private_fields(self):
        for values in [{"visibility": "invalid"}, {"q": "a" * 121}]:
            response = self.client.get(self.url("skills"), values)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(list(response.context["page"]), [])
        self.grant("auth.view_user")
        first = self.client.get(self.url("users"), {"password__startswith": "pbkdf2"})
        second = self.client.get(self.url("users"), {"password__startswith": "impossible"})
        self.assertEqual(first.context["page"].paginator.count, second.context["page"].paginator.count)
        self.assertNotContains(first, self.root.password)
        self.assertEqual(self.client.get(self.url("chats")).status_code, 404)

    def test_pagination_preserves_search_filters_and_has_bounded_queries(self):
        SkillListing.objects.bulk_create([SkillListing(owner=self.recipient, title=f"Paged lesson {i}",
            category="music", description="A practical music lesson.", proficiency_level="beginner") for i in range(30)])
        self.grant("skills.view_skilllisting")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url("skills"), {"q": "Paged", "category": "music"})
        self.assertEqual(len(response.context["rows"]), 25)
        self.assertEqual(response.context["page"].paginator.count, 30)
        self.assertContains(response, "q=Paged&amp;category=music&amp;page=2")
        self.assertLessEqual(len(queries), 10)
        second = self.client.get(self.url("skills"), {"q": "Paged", "category": "music", "page": 2})
        self.assertEqual(len(second.context["rows"]), 5)
        self.assertEqual(self.client.get(self.url("skills"), {"page": "bad"}).status_code, 200)

    def test_empty_results_have_clear_action_and_missing_record_is_404(self):
        response = self.client.get(self.url("skills"), {"q": "no-such-skill"})
        self.assertContains(response, "No matching skill listings")
        self.assertContains(response, "Clear search and filters")
        self.assertEqual(self.client.get(reverse("management:detail", args=["skills", 999999])).status_code, 404)

    def test_skill_hide_restore_reuses_audited_actions_and_preserves_barter_references(self):
        original = (self.requested.title, self.requested.description, self.accepted.requested_skill_id)
        self.grant("skills.view_skilllisting", "skills.change_skilllisting")
        config = admin.site._registry[SkillListing]
        with patch.object(config, "hide_selected", wraps=config.hide_selected) as handler:
            self.assertRedirects(self.action("skills", self.requested, "hide"), self.url("skills", self.requested))
            handler.assert_called_once()
        self.requested.refresh_from_db()
        self.assertTrue(self.requested.is_hidden)
        self.assertEqual((self.requested.title, self.requested.description, self.accepted.requested_skill_id), original)
        self.assertTrue(LogEntry.objects.filter(user=self.staff, object_id=str(self.requested.pk), change_message="Hidden by moderation.").exists())
        self.assertRedirects(self.action("skills", self.requested, "restore"), self.url("skills", self.requested))
        self.requested.refresh_from_db()
        self.assertFalse(self.requested.is_hidden)
        self.assertEqual(LogEntry.objects.filter(user=self.staff, change_message="Restored by moderation.").count(), 1)

    def test_view_only_moderator_cannot_hide_and_replay_does_not_duplicate_audit(self):
        self.grant("skills.view_skilllisting")
        self.assertNotContains(self.client.get(self.url("skills", self.requested)), "Apply action")
        self.assertEqual(self.action("skills", self.requested, "hide").status_code, 403)
        self.grant("skills.change_skilllisting")
        self.assertEqual(self.action("skills", self.requested, "hide").status_code, 302)
        self.assertEqual(self.action("skills", self.requested, "hide").status_code, 400)
        self.assertEqual(LogEntry.objects.filter(user=self.staff, change_message="Hidden by moderation.").count(), 1)

    def test_moderation_changes_public_skill_visibility(self):
        self.action("skills", self.requested, "hide")
        guest = Client()
        self.assertNotContains(guest.get(reverse("skills:list")), self.requested.title)
        self.assertEqual(guest.get(self.requested.get_absolute_url()).status_code, 404)
        self.action("skills", self.requested, "restore")
        self.assertContains(guest.get(reverse("skills:list")), self.requested.title)

    def test_review_moderation_preserves_rating_comment_and_public_aggregate(self):
        review = self.submit(self.settled(), text="An original review.")
        self.grant("reviews.view_review")
        self.assertEqual(self.action("reviews", review, "hide").status_code, 403)
        self.grant("reviews.change_review")
        self.assertEqual(self.action("reviews", review, "hide", rating=1, text="tampered").status_code, 302)
        review.refresh_from_db()
        self.assertEqual((review.rating, review.text, review.is_hidden), (5, "An original review.", True))
        self.assertEqual(Client().get(reverse("reviews:profile", args=[self.recipient.pk])).context["summary"]["count"], 0)
        self.assertEqual(self.action("reviews", review, "restore").status_code, 302)
        self.assertEqual(Client().get(reverse("reviews:profile", args=[self.recipient.pk])).context["summary"]["count"], 1)

    def test_csrf_and_explicit_confirmation_required_for_actions(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.root)
        self.assertEqual(self.action("skills", self.requested, "hide", client=csrf_client).status_code, 403)
        self.assertEqual(self.action("skills", self.requested, "hide", confirm="").status_code, 400)
        self.assertEqual(self.client.get(self.url("skills", self.requested, True)).status_code, 405)
        detail = csrf_client.get(self.url("skills", self.requested))
        self.assertContains(detail, "csrfmiddlewaretoken")
        token = csrf_client.cookies["csrftoken"].value
        self.assertEqual(self.action("skills", self.requested, "hide", client=csrf_client, csrfmiddlewaretoken=token).status_code, 302)

    def test_protected_financial_and_session_data_cannot_be_mutated_even_by_superuser(self):
        session = self.settled()
        targets = [("wallets", self.sender.wallet), ("transactions", CreditTransaction.objects.first()),
                   ("sessions", session), ("barters", self.accepted), ("notifications", Notification.objects.first())]
        snapshot = {type(obj).__name__: type(obj).objects.get(pk=obj.pk).__dict__.copy() for _, obj in targets}
        balances = list(Wallet.objects.order_by("pk").values_list("pk", "balance"))
        ledger = list(CreditTransaction.objects.order_by("pk").values())
        for key, obj in targets:
            with self.subTest(section=key):
                for action in ["delete", "settle", "hide", "edit", "activate"]:
                    self.assertEqual(self.action(key, obj, action, balance=999, status="pending", amount=99).status_code, 403)
                self.assertEqual(self.client.post(self.url(key, obj), {"balance": 999}).status_code, 405)
                fresh = type(obj).objects.get(pk=obj.pk).__dict__.copy()
                fresh.pop("_state")
                before = snapshot[type(obj).__name__].copy()
                before.pop("_state")
                self.assertEqual(fresh, before)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("pk", "balance")), balances)
        self.assertEqual(list(CreditTransaction.objects.order_by("pk").values()), ledger)

    def test_model_change_permissions_do_not_enable_financial_editing(self):
        self.grant("credits.view_wallet", "credits.change_wallet", "credits.delete_wallet")
        self.assertEqual(self.client.get(self.url("wallets", self.sender.wallet)).status_code, 200)
        self.assertEqual(self.action("wallets", self.sender.wallet, "edit", balance=999).status_code, 403)
        self.assertEqual(Wallet.objects.get(user=self.sender).balance, 5)
        self.assertEqual(self.client.get(self.url("transactions")).status_code, 403)

    def test_account_activation_reuses_existing_privileged_and_self_protections(self):
        self.grant("auth.view_user", "auth.change_user")
        self.assertEqual(self.action("users", self.root, "deactivate").status_code, 403)
        self.assertEqual(self.action("users", self.staff, "deactivate").status_code, 403)
        self.assertEqual(self.action("users", self.sender, "deactivate", is_superuser="on").status_code, 302)
        self.sender.refresh_from_db()
        self.assertFalse(self.sender.is_active)
        self.assertFalse(self.sender.is_superuser)
        self.assertTrue(LogEntry.objects.filter(user=self.staff, change_message="Account deactivated.").exists())
        self.assertEqual(self.action("users", self.sender, "activate").status_code, 302)
        self.sender.refresh_from_db()
        self.assertTrue(self.sender.is_active)

    def test_passwords_and_chat_content_never_appear_or_influence_search(self):
        body = "PRIVATE CHAT CONTENT Sentinel-834"
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content=body)
        self.grant("auth.view_user", "barters.view_barterrequest", "barters.view_bartermessage")
        for url in [self.url(), self.url("users", self.root), self.url("barters", self.accepted)]:
            response = self.client.get(url)
            self.assertNotContains(response, body)
            self.assertNotContains(response, self.root.password)
        self.assertEqual(self.client.get(self.url("barters"), {"q": body}).context["page"].paginator.count, 0)
        self.assertEqual(self.client.get(self.url("messages")).status_code, 404)

    def test_xss_strings_are_escaped_and_external_next_is_ignored(self):
        SkillListing.objects.filter(pk=self.requested.pk).update(title='<script>alert("unsafe")</script>')
        response = self.client.get(self.url("skills", self.requested))
        self.assertNotContains(response, '<script>alert("unsafe")</script>')
        self.assertContains(response, "&lt;script&gt;")
        response = self.action("skills", self.requested, "hide", next="https://example.invalid/steal")
        self.assertEqual(response.url, self.url("skills", self.requested))

    def test_overview_session_visibility_respects_states_and_settlement(self):
        future = timezone.now() + timedelta(days=4)
        def proposal(status="confirmed", **extra):
            return BarterSession.objects.create(barter_request=self.accepted, proposed_by=self.sender,
                scheduled_for=future, status=status, provider=self.recipient, learner=self.sender,
                delivered_skill=self.requested, skill_title=self.requested.title, duration_hours=1, **extra)
        upcoming = proposal()
        proposal("pending")
        proposal("declined")
        completed = self.settled()
        BarterSession.objects.filter(pk=completed.pk).update(scheduled_for=future)
        self.grant("barters.view_bartersession")
        response = self.client.get(self.url())
        self.assertEqual(list(response.context["upcoming"]), [upcoming])
        self.assertEqual(response.context["recent"], [])

    def test_member_navigation_only_offers_management_to_staff(self):
        self.assertContains(self.client.get(reverse("accounts:dashboard")), self.url())
        self.client.force_login(self.sender)
        self.assertNotContains(self.client.get(reverse("accounts:dashboard")), self.url())

    def test_direct_detail_routes_and_actions_require_each_models_permission(self):
        session = self.settled()
        review = self.submit(session)
        targets = {"users": self.sender, "profiles": self.sender.profile, "skills": self.requested,
                   "barters": self.accepted, "sessions": session, "wallets": self.sender.wallet,
                   "transactions": CreditTransaction.objects.first(), "reviews": review,
                   "notifications": Notification.objects.first()}
        self.sender.profile.bio = "Private profile regression sentinel"
        self.sender.profile.save(update_fields=["bio"])
        self.client.force_login(self.staff)
        for key, obj in targets.items():
            with self.subTest(section=key):
                denied = self.client.get(self.url(key, obj))
                self.assertEqual(denied.status_code, 403)
                self.assertNotContains(denied, self.sender.email, status_code=403)
                self.assertNotContains(denied, self.sender.profile.bio, status_code=403)
                self.assertEqual(self.action(key, obj, "hide").status_code, 403)
        self.grant("accounts.view_userprofile")
        profile = self.client.get(self.url("profiles", self.sender.profile))
        self.assertContains(profile, self.sender.profile.bio)
        self.assertNotContains(profile, self.sender.email)
        self.assertEqual(self.client.get(self.url("users", self.sender)).status_code, 403)
        self.assertEqual(self.client.get(self.url("wallets", self.sender.wallet)).status_code, 403)

    def test_management_logout_is_post_and_csrf_protected_and_revokes_access(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.root)
        logout = reverse("accounts:logout")
        self.assertEqual(client.get(logout).status_code, 405)
        self.assertEqual(client.post(logout).status_code, 403)
        response = client.get(self.url())
        self.assertContains(response, f'action="{logout}"')
        self.assertContains(response, "Sign out")
        token = client.cookies["csrftoken"].value
        self.assertEqual(client.post(logout, {"csrfmiddlewaretoken": token}).status_code, 302)
        self.assertRedirects(client.get(self.url()), reverse("accounts:login") + "?next=" + self.url(), fetch_redirect_response=False)

    def test_legacy_sessions_display_missing_terms_without_inventing_roles_or_credits(self):
        legacy = BarterSession.objects.create(
            barter_request=self.accepted, proposed_by=self.sender,
            scheduled_for=timezone.now() + timedelta(days=2), status="confirmed",
        )
        balances = list(Wallet.objects.order_by("pk").values_list("pk", "balance"))
        entries = CreditTransaction.objects.count()
        overview = self.client.get(self.url())
        self.assertContains(overview, "Legacy provider unavailable")
        self.assertContains(overview, "Legacy learner unavailable")
        self.assertContains(overview, "— hr")
        detail = self.client.get(self.url("sessions", legacy))
        values = {field["label"]: field["value"] for field in detail.context["fields"]}
        for field in ["Provider", "Learner", "Duration hours", "Delivered skill", "Settled at"]:
            self.assertEqual(values[field], "—")
        self.assertEqual(detail.context["action_form"], None)
        self.assertEqual(self.action("sessions", legacy, "settle").status_code, 403)
        self.assertEqual(list(Wallet.objects.order_by("pk").values_list("pk", "balance")), balances)
        self.assertEqual(CreditTransaction.objects.count(), entries)
