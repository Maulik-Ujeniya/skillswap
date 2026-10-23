from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from accounts.models import UserProfile
from barters.models import BarterRequest, BarterMessage, BarterSession
from barters.services import create_barter_request, send_barter_message
from credits.models import Wallet, CreditTransaction
from notifications.models import Notification
from reviews.models import Review
from reviews.services import submit_review
from reviews.tests import ReviewFixtures
from skills.models import SkillListing

User = get_user_model()


class AdminManagementTests(ReviewFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.root = User.objects.create_superuser(username="platform_admin", email="root@example.com", password="Test-Admin!591")
        cls.staff = User.objects.create_user(username="moderator", is_staff=True)
        cls.group = Group.objects.create(name="Test moderation group")

    def setUp(self):
        self.client.force_login(self.root)

    def grant(self, *names):
        for name in names:
            app, codename = name.split(".")
            self.staff.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
        self.staff = User.objects.get(pk=self.staff.pk)

    def url(self, model, view="changelist", obj=None):
        name = f"admin:{model._meta.app_label}_{model._meta.model_name}_{view}"
        return reverse(name, args=[obj.pk] if obj else [])

    def action(self, model, action, objects, client=None, **extra):
        return (client or self.client).post(self.url(model), {
            "action": action, "_selected_action": [obj.pk for obj in objects], **extra,
        })

    def test_site_branding_and_normal_user_admin_access(self):
        self.assertContains(self.client.get(reverse("admin:index")), "SkillSwap administration")
        guest = Client()
        self.assertEqual(guest.get(reverse("admin:index")).status_code, 302)
        guest.force_login(self.sender)
        self.assertEqual(guest.get(self.url(Wallet)).status_code, 302)

    def test_all_required_models_registered_and_staff_needs_explicit_permissions(self):
        models = [User, UserProfile, SkillListing, BarterRequest, BarterMessage,
                  BarterSession, Wallet, CreditTransaction, Review, Notification]
        self.client.force_login(self.staff)
        for model in models:
            with self.subTest(model=model.__name__):
                self.assertIn(model, admin.site._registry)
                self.assertEqual(self.client.get(self.url(model)).status_code, 403)
        self.grant("credits.view_wallet")
        self.assertEqual(self.client.get(self.url(Wallet)).status_code, 200)
        self.assertEqual(self.client.get(self.url(CreditTransaction)).status_code, 403)

    def test_superuser_lists_and_details_render_for_all_models(self):
        session = self.settled()
        message = send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Moderation message")
        review = self.submit(session)
        objects = [self.sender, self.sender.profile, self.requested, self.accepted,
                   message, session, self.sender.wallet, self.sender.wallet.transactions.first(),
                   review, Notification.objects.first()]
        for obj in objects:
            with self.subTest(model=type(obj).__name__):
                self.assertEqual(self.client.get(self.url(type(obj))).status_code, 200)
                self.assertEqual(self.client.get(self.url(type(obj), "change", obj)).status_code, 200)

    def test_admin_search_filters_and_pagination_configuration(self):
        for model in [User, UserProfile, SkillListing, BarterRequest, BarterMessage,
                      BarterSession, Wallet, CreditTransaction, Review, Notification]:
            model_admin = admin.site._registry[model]
            self.assertTrue(model_admin.search_fields, model.__name__)
            self.assertTrue(model_admin.list_filter, model.__name__)
            self.assertEqual(model_admin.list_per_page, 50)
            self.assertTrue(model_admin.ordering)
        response = self.client.get(self.url(SkillListing), {"q": self.requested.title})
        self.assertIn(self.requested, response.context["cl"].result_list)
        self.assertEqual(self.client.get(self.url(User), {"q": self.sender.username}).context["cl"].result_count, 1)

    def test_view_only_staff_can_inspect_global_barter_history_but_not_mutate(self):
        self.grant("barters.view_barterrequest")
        self.client.force_login(self.staff)
        response = self.client.get(self.url(BarterRequest), {"q": self.sender.username})
        self.assertIn(self.accepted, response.context["cl"].result_list)
        self.assertEqual(self.client.get(self.url(BarterRequest, "change", self.accepted)).status_code, 200)
        self.assertEqual(self.client.post(self.url(BarterRequest, "change", self.accepted), {"status": "rejected"}).status_code, 403)
        self.accepted.refresh_from_db()
        self.assertEqual(self.accepted.status, "accepted")

    def test_private_message_body_visible_only_to_superuser(self):
        message = send_barter_message(request_id=self.accepted.pk, sender=self.sender,
                                     content="TOP SECRET CHAT BODY <script>unsafe</script>")
        detail = self.url(BarterMessage, "change", message)
        self.assertContains(self.client.get(detail), "TOP SECRET CHAT BODY")
        self.assertNotContains(self.client.get(detail), "<script>unsafe</script>")
        self.grant("barters.view_bartermessage", "barters.change_bartermessage")
        self.client.force_login(self.staff)
        for url in [detail, self.url(BarterMessage), self.url(BarterMessage) + "?q=TOP+SECRET"]:
            self.assertNotContains(self.client.get(url), "TOP SECRET CHAT BODY")
        self.assertContains(self.client.get(detail), "restricted to superusers")
        # Body search must not become a side channel for ordinary staff.
        response = self.client.get(self.url(BarterMessage), {"q": "TOP SECRET"})
        self.assertEqual(response.context["cl"].result_count, 0)
        for lookup in ["content", "content__icontains", "content__startswith"]:
            self.assertEqual(self.client.get(self.url(BarterMessage), {lookup: "TOP SECRET"}).status_code, 400)
        self.assertEqual(self.client.post(detail, {"content": "Changed"}).status_code, 403)

    def test_balances_transactions_and_settled_sessions_are_read_only(self):
        session = self.settled()
        entry = session.credit_transactions.first()
        wallet = Wallet.objects.get(user=self.sender)
        before = [list(model.objects.order_by("pk").values()) for model in [Wallet, CreditTransaction, BarterSession]]
        for obj, payload in [(wallet, {"balance": 999}), (entry, {"amount": 999}),
                             (session, {"status": "pending", "settled_at": "", "duration_hours": 8})]:
            with self.subTest(model=type(obj).__name__):
                self.assertEqual(self.client.post(self.url(type(obj), "change", obj), payload).status_code, 403)
                self.assertEqual(self.client.post(self.url(type(obj), "delete", obj), {"post": "yes"}).status_code, 403)
                self.assertEqual(self.client.post(self.url(type(obj), "add"), payload).status_code, 403)
                self.action(type(obj), "delete_selected", [obj], post="yes")
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in [Wallet, CreditTransaction, BarterSession]])

    def test_even_staff_with_change_delete_permissions_cannot_edit_financial_history(self):
        self.grant("credits.view_wallet", "credits.change_wallet", "credits.delete_wallet",
                   "credits.add_credittransaction", "credits.change_credittransaction", "credits.delete_credittransaction")
        self.client.force_login(self.staff)
        wallet = Wallet.objects.get(user=self.sender)
        self.assertEqual(self.client.post(self.url(Wallet, "change", wallet), {"balance": 0}).status_code, 403)
        self.assertEqual(self.client.post(self.url(Wallet, "delete", wallet)).status_code, 403)
        self.assertEqual(self.client.post(self.url(CreditTransaction, "add"), {"amount": 5}).status_code, 403)

    def test_destructive_user_and_skill_bulk_operations_disabled(self):
        session = self.settled()
        self.assertEqual(self.client.post(self.url(User, "delete", self.sender), {"post": "yes"}).status_code, 403)
        self.assertEqual(self.client.post(self.url(SkillListing, "delete", self.requested), {"post": "yes"}).status_code, 403)
        for model, obj in [(User, self.sender), (SkillListing, self.requested), (BarterRequest, self.accepted)]:
            self.action(model, "delete_selected", [obj], post="yes")
            self.assertTrue(model.objects.filter(pk=obj.pk).exists())
        self.assertTrue(BarterSession.objects.filter(pk=session.pk).exists())

    def test_skill_hide_restore_is_permission_checked_audited_and_non_destructive(self):
        self.grant("skills.view_skilllisting")
        self.client.force_login(self.staff)
        self.action(SkillListing, "hide_selected", [self.requested])
        self.requested.refresh_from_db()
        self.assertFalse(self.requested.is_hidden)
        self.grant("skills.change_skilllisting")
        self.action(SkillListing, "hide_selected", [self.requested])
        self.requested.refresh_from_db()
        self.assertTrue(self.requested.is_hidden)
        self.assertTrue(BarterRequest.objects.filter(pk=self.accepted.pk).exists())
        self.assertTrue(LogEntry.objects.filter(user=self.staff, object_id=str(self.requested.pk), change_message="Hidden by moderation.").exists())
        self.action(SkillListing, "restore_selected", [self.requested])
        self.requested.refresh_from_db()
        self.assertFalse(self.requested.is_hidden)
        self.assertEqual(self.requested.title, "Python lessons")

    def test_hidden_skill_excluded_from_public_search_detail_and_new_requests(self):
        self.action(SkillListing, "hide_selected", [self.requested])
        public = Client()
        for query in [{}, {"q": self.requested.title}, {"category": self.requested.category}]:
            response = public.get(reverse("skills:list"), query)
            self.assertNotIn(self.requested, list(response.context["listings"]))
        self.assertEqual(public.get(self.requested.get_absolute_url()).status_code, 404)
        public.force_login(self.sender)
        self.assertEqual(public.get(reverse("barters:create", args=[self.requested.pk])).status_code, 404)
        with self.assertRaises(ValidationError):
            create_barter_request(sender=self.sender, requested_skill=self.requested, message="Bypass")
        # Existing participants retain barter, chat and scheduling access.
        self.assertEqual(public.get(reverse("barters:my_requests")).status_code, 200)
        self.assertEqual(public.get(reverse("barters:chat", args=[self.accepted.pk])).status_code, 200)
        self.assertEqual(public.get(reverse("barters:sessions", args=[self.accepted.pk])).status_code, 200)
        public.force_login(self.recipient)
        self.assertEqual(public.get(self.requested.get_absolute_url()).status_code, 200)

    def test_owner_form_cannot_restore_hidden_skill_or_change_moderation_state(self):
        self.action(SkillListing, "hide_selected", [self.requested])
        self.client.force_login(self.recipient)
        response = self.client.post(reverse("skills:edit", args=[self.requested.pk]), {
            "title": "Owner edited lesson", "description": "A useful longer lesson description.",
            "category": "technology", "proficiency_level": "advanced", "availability_status": "available", "is_hidden": False,
        })
        self.assertEqual(response.status_code, 302)
        self.requested.refresh_from_db()
        self.assertTrue(self.requested.is_hidden)
        self.assertEqual(self.requested.title, "Owner edited lesson")

    def test_hidden_offered_skill_cannot_be_used_for_new_offer(self):
        self.action(SkillListing, "hide_selected", [self.offered])
        self.client.force_login(self.sender)
        response = self.client.get(reverse("barters:create", args=[self.requested.pk]))
        self.assertNotIn(self.offered, response.context["form"].fields["offered_skill"].queryset)
        with self.assertRaises(ValidationError):
            create_barter_request(sender=self.sender, requested_skill=self.requested, offered_skill=self.offered, message="Bypass")

    def test_review_hide_restore_preserves_original_and_excludes_rating(self):
        session = self.settled()
        review = self.submit(session, rating=5, text="Preserve this original")
        second = self.submit(self.settled(), rating=1, text="Other review")
        original = Review.objects.filter(pk=review.pk).values().get()
        self.action(Review, "hide_selected", [review])
        current = Review.objects.filter(pk=review.pk).values().get()
        self.assertEqual({k: v for k, v in current.items() if k != "is_hidden"}, {k: v for k, v in original.items() if k != "is_hidden"})
        response = Client().get(reverse("reviews:profile", args=[self.recipient.pk]))
        self.assertContains(response, "1.0 / 5 stars")
        self.assertNotContains(response, "Preserve this original")
        with self.assertRaises(ValidationError):
            submit_review(session_id=session.pk, reviewer=self.sender, rating=2)
        self.action(Review, "restore_selected", [review])
        self.assertContains(Client().get(reverse("reviews:profile", args=[self.recipient.pk])), "3.0 / 5 stars")
        self.assertTrue(Review.objects.filter(pk=second.pk).exists())

    def test_review_moderator_cannot_rewrite_rating_comment_or_original_fields(self):
        review = self.submit(self.settled())
        self.grant("reviews.view_review", "reviews.change_review", "reviews.delete_review")
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(self.url(Review, "change", review), {"rating": 1, "text": "Changed"}).status_code, 403)
        self.assertEqual(self.client.post(self.url(Review, "delete", review)).status_code, 403)
        with self.assertRaises(ValidationError):
            Review.objects.filter(pk=review.pk).update(is_hidden=True, rating=1)
        self.action(Review, "hide_selected", [review], rating=1, text="Changed")
        review.refresh_from_db()
        self.assertTrue(review.is_hidden)
        self.assertEqual((review.rating, review.text), (5, "A helpful lesson."))

    def test_moderation_actions_require_csrf(self):
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.root)
        self.assertEqual(self.action(SkillListing, "hide_selected", [self.requested], client=secure).status_code, 403)
        secure.get(self.url(SkillListing))
        response = self.action(SkillListing, "hide_selected", [self.requested], client=secure,
                               csrfmiddlewaretoken=secure.cookies["csrftoken"].value)
        self.assertEqual(response.status_code, 302)

    def test_notification_delivery_admin_global_but_public_inbox_remains_private(self):
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="For recipient")
        item = Notification.objects.filter(recipient=self.recipient).first()
        self.grant("notifications.view_notification")
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url(Notification, "change", item)).status_code, 200)
        self.assertEqual(self.client.post(self.url(Notification, "change", item), {"is_read": True}).status_code, 403)
        self.assertEqual(self.client.get(reverse("notifications:open", args=[item.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("notifications:read", args=[item.pk])).status_code, 404)

    def test_account_listing_related_links_and_password_hash_not_exposed(self):
        detail = self.url(User, "change", self.root)
        response = self.client.get(detail)
        self.assertContains(response, "Related activity")
        self.assertContains(response, "Time credits (read-only)")
        self.assertNotContains(response, self.root.password)
        self.assertNotContains(response, "pbkdf2_sha256$")
        self.grant("auth.view_user")
        self.client.force_login(self.staff)
        response = self.client.get(detail)
        self.assertNotContains(response, self.url(Wallet))
        self.assertNotContains(response, "Time credits (read-only)")
        self.assertNotContains(response, self.root.password)

    def test_staff_can_deactivate_ordinary_accounts_but_not_privileged_or_self(self):
        self.grant("auth.view_user", "auth.change_user")
        self.client.force_login(self.staff)
        self.action(User, "deactivate_accounts", [self.sender, self.root, self.staff])
        self.sender.refresh_from_db()
        self.root.refresh_from_db()
        self.staff.refresh_from_db()
        self.assertFalse(self.sender.is_active)
        self.assertTrue(self.root.is_active)
        self.assertTrue(self.staff.is_active)
        self.action(User, "activate_accounts", [self.sender])
        self.sender.refresh_from_db()
        self.assertTrue(self.sender.is_active)

    def test_view_only_account_staff_cannot_activate_deactivate(self):
        self.grant("auth.view_user")
        self.client.force_login(self.staff)
        self.action(User, "deactivate_accounts", [self.sender])
        self.sender.refresh_from_db()
        self.assertTrue(self.sender.is_active)

    def test_staff_cannot_escalate_roles_or_change_privileged_accounts(self):
        self.grant("auth.view_user", "auth.change_user", "auth.change_group")
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(self.url(User, "change", self.root), {"username": "takeover"}).status_code, 403)
        response = self.client.post(self.url(User, "change", self.sender), {
            "username": self.sender.username, "email": self.sender.email, "is_active": "on",
            "is_staff": "on", "is_superuser": "on", "groups": [self.group.pk],
        })
        self.assertEqual(response.status_code, 302)
        self.sender.refresh_from_db()
        self.assertFalse(self.sender.is_staff)
        self.assertFalse(self.sender.is_superuser)
        self.assertFalse(self.sender.groups.exists())
        self.assertEqual(self.client.post(self.url(Group, "change", self.group), {"name": "Escalate"}).status_code, 403)
        password_url = reverse("admin:auth_user_password_change", args=[self.root.pk])
        self.assertEqual(self.client.post(password_url, {"password1": "Reset-Test!84", "password2": "Reset-Test!84"}).status_code, 403)

    def test_profile_edit_uses_existing_validation_and_cannot_reassign_user(self):
        self.grant("accounts.view_userprofile", "accounts.change_userprofile")
        self.client.force_login(self.staff)
        profile = self.sender.profile
        response = self.client.post(self.url(UserProfile, "change", profile), {
            "user": self.root.pk, "bio": "Moderated profile", "location": "Surat", "skills": "Python", "interests": "Design",
        })
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.user_id, self.sender.pk)
        self.assertEqual(profile.bio, "Moderated profile")
        self.assertEqual(admin.site._registry[UserProfile].form.__name__, "ProfileForm")
