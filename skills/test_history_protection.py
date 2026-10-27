"""Referenced listings must retain their exchange and financial history."""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from barters.models import BarterMessage, BarterRequest, BarterSession
from barters.services import send_barter_message
from barters.tests import make_skill
from credits.models import CreditTransaction, Wallet
from credits.services import confirm_completion
from credits.tests import CreditFixtures
from notifications.models import Notification
from reviews.models import Review
from reviews.services import submit_review
from skills.models import SkillListing


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SkillHistoryProtectionTests(CreditFixtures, TestCase):
    def setUp(self):
        self.client.force_login(self.recipient)

    def url(self, skill):
        return reverse("skills:delete", args=[skill.pk])

    def snapshot(self):
        return {model._meta.label: list(model.objects.order_by("pk").values())
                for model in (SkillListing, BarterRequest, BarterMessage, BarterSession,
                              Review, Notification, Wallet, CreditTransaction)}

    def history(self):
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content="Synthetic retained history")
        session = self.ended()
        confirm_completion(session_id=session.pk, actor=self.sender)
        confirm_completion(session_id=session.pk, actor=self.recipient)
        submit_review(session_id=session.pk, reviewer=self.sender, rating=5, text="Synthetic review")
        return session

    def test_requested_and_offered_listings_are_protected_for_every_barter_status(self):
        for status in BarterRequest.Status.values:
            request = self.make_request(status=status)
            for skill in (self.requested, self.offered):
                with self.subTest(status=status, skill=skill.pk):
                    before = self.snapshot()
                    with self.assertRaises(ProtectedError):
                        skill.delete()
                    self.assertEqual(before, self.snapshot())
            request.delete()  # Disposable fixture only; no public request-deletion route.

    def test_queryset_delete_is_protected_and_does_not_partially_delete_unused_skills(self):
        unused = make_skill(self.recipient, "An unused skill")
        before = self.snapshot()
        with self.assertRaises(ProtectedError):
            SkillListing.objects.filter(pk__in=[unused.pk, self.requested.pk]).delete()
        self.assertEqual(before, self.snapshot())

    def test_delivered_skill_reference_is_protected_independently_of_current_offer(self):
        session = self.ended(skill=self.offered)
        # Historical fixture with an offer no longer recorded on the barter.
        BarterRequest.objects.filter(pk=self.accepted.pk).update(offered_skill=None)
        before = self.snapshot()
        with self.assertRaises(ProtectedError):
            self.offered.delete()
        self.assertEqual(before, self.snapshot())
        session.refresh_from_db()
        self.assertEqual(session.delivered_skill_id, self.offered.pk)

    def test_owner_get_explains_protection_without_a_permanent_delete_button(self):
        before = self.snapshot()
        response = self.client.get(self.url(self.requested))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This skill is part of an exchange")
        self.assertContains(response, "cannot be deleted")
        self.assertContains(response, 'href="' + reverse("skills:edit", args=[self.requested.pk]) + '"')
        self.assertNotContains(response, "Delete skill permanently")
        self.assertEqual(before, self.snapshot())

    def test_owner_post_keeps_settled_exchange_chat_review_notifications_and_ledger(self):
        session = self.history()
        before = self.snapshot()
        response = self.client.post(self.url(self.requested))
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "Keeping it preserves exchange history", status_code=409)
        self.assertNotContains(response, "Delete skill permanently", status_code=409)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(session.credit_transactions.count(), 2)
        self.assertEqual(Review.objects.get().session_id, session.pk)
        self.assert_balances(sender=3, recipient=7)

    def test_owner_of_offered_skill_cannot_detach_the_offer_by_post(self):
        self.client.force_login(self.sender)
        before = self.snapshot()
        self.assertEqual(self.client.post(self.url(self.offered)).status_code, 409)
        self.assertEqual(before, self.snapshot())

    def test_unused_skill_still_uses_existing_confirmation_and_delete_flow(self):
        skill = make_skill(self.recipient, "Not referenced anywhere")
        response = self.client.get(self.url(skill))
        self.assertContains(response, "Delete skill permanently")
        self.assertTrue(SkillListing.objects.filter(pk=skill.pk).exists())
        self.assertRedirects(self.client.post(self.url(skill)), reverse("skills:my_skills"))
        self.assertFalse(SkillListing.objects.filter(pk=skill.pk).exists())
        self.assertTrue(BarterRequest.objects.filter(pk=self.accepted.pk).exists())
        self.assert_balances()

    def test_reference_added_after_confirmation_page_is_still_protected(self):
        skill = make_skill(self.recipient, "Referenced after GET")
        self.assertContains(self.client.get(self.url(skill)), "Delete skill permanently")
        self.make_request(requested_skill=skill)
        before = self.snapshot()
        self.assertEqual(self.client.post(self.url(skill)).status_code, 409)
        self.assertEqual(before, self.snapshot())

    def test_outsiders_guests_and_csrf_cannot_delete_or_learn_protection_details(self):
        before = self.snapshot()
        self.client.force_login(self.stranger)
        for action in (self.client.get, self.client.post):
            self.assertEqual(action(self.url(self.requested)).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(self.url(self.requested)).status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.recipient)
        self.assertEqual(csrf.post(self.url(self.requested)).status_code, 403)
        self.assertEqual(before, self.snapshot())

    def test_admin_deletion_and_forged_bulk_delete_remain_disabled(self):
        superuser = get_user_model().objects.create_superuser(username="history_admin", password="SyntheticOnly!84")
        self.client.force_login(superuser)
        config = admin.site._registry[SkillListing]
        request = RequestFactory().get("/admin/")
        request.user = superuser
        self.assertFalse(config.has_delete_permission(request, self.requested))
        self.assertNotIn("delete_selected", config.get_actions(request))
        before = self.snapshot()
        self.assertEqual(self.client.post(reverse("admin:skills_skilllisting_delete", args=[self.requested.pk]), {"post":"yes"}).status_code, 403)
        self.client.post(reverse("admin:skills_skilllisting_changelist"), {"action":"delete_selected", "_selected_action":[self.requested.pk], "post":"yes"})
        self.assertEqual(before, self.snapshot())

    def test_postgresql_foreign_keys_reject_direct_sql_removal_of_referenced_skills(self):
        # Bypass ORM collection only in disposable test rows to verify DB enforcement.
        self.ended(skill=self.offered)
        for skill in (self.requested, self.offered):
            with self.subTest(skill=skill.pk):
                before = self.snapshot()
                with self.assertRaises(IntegrityError), transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("DELETE FROM skills_skilllisting WHERE id = %s", [skill.pk])
                        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
                self.assertEqual(before, self.snapshot())
