"""Owner edits must never write moderator-owned visibility, even when stale."""
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import SkillListingForm
from .models import SkillListing
from .tests import listing_data


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class OwnerEditModerationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.owner = User.objects.create_user(username="race_owner")
        cls.other = User.objects.create_user(username="race_outsider")
        cls.root = User.objects.create_superuser(username="race_moderator")
        cls.listing = SkillListing.objects.create(owner=cls.owner, **listing_data())
        cls.unrelated = SkillListing.objects.create(owner=cls.other, **listing_data(title="Unrelated lesson"))

    def setUp(self):
        self.client.force_login(self.owner)
        self.moderator = Client()
        self.moderator.force_login(self.root)
        self.url = reverse("skills:edit", args=[self.listing.pk])
        self.unrelated_before = SkillListing.objects.filter(pk=self.unrelated.pk).values().get()

    def moderate(self, hidden):
        response = self.moderator.post(reverse("admin:skills_skilllisting_changelist"), {
            "action": "hide_selected" if hidden else "restore_selected",
            "_selected_action": [self.listing.pk],
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SkillListing.objects.get(pk=self.listing.pk).is_hidden, hidden)

    def audit_messages(self):
        return list(LogEntry.objects.filter(
            content_type__app_label="skills", content_type__model="skilllisting",
            object_id=str(self.listing.pk),
        ).order_by("pk").values_list("change_message", flat=True))

    def assert_unrelated_unchanged(self):
        self.assertEqual(SkillListing.objects.filter(pk=self.unrelated.pk).values().get(), self.unrelated_before)

    def assert_public_visibility(self, visible):
        public = Client()
        self.assertEqual(public.get(self.listing.get_absolute_url()).status_code, 200 if visible else 404)
        response = public.get(reverse("skills:list"))
        listings = list(response.context["listings"])
        self.assertEqual(self.listing.pk in [listing.pk for listing in listings], visible)

    def test_normal_edit_updates_owner_fields_and_timestamp_only(self):
        before = SkillListing.objects.filter(pk=self.listing.pk).values().get()
        data = listing_data(title="Owner updated lesson", category="languages",
                            proficiency_level="expert", availability_status="limited")
        response = self.client.post(self.url, data)
        self.assertRedirects(response, self.listing.get_absolute_url())
        self.listing.refresh_from_db()
        for field, value in data.items():
            self.assertEqual(getattr(self.listing, field), value)
        self.assertEqual(self.listing.owner_id, before["owner_id"])
        self.assertEqual(self.listing.created_at, before["created_at"])
        self.assertGreater(self.listing.updated_at, before["updated_at"])
        self.assertFalse(self.listing.is_hidden)
        self.assertEqual(self.audit_messages(), [])
        self.assert_unrelated_unchanged()

    def test_stale_owner_post_cannot_reverse_audited_hide(self):
        original = SkillListingForm.is_valid

        def hide_after_validation(form):
            valid = original(form)
            self.assertTrue(valid, form.errors)
            self.assertFalse(form.instance.is_hidden)
            # Exact race boundary: owner instance is loaded/validated before
            # the audited moderation action finishes, then owner saving resumes.
            self.moderate(True)
            return valid

        with patch.object(SkillListingForm, "is_valid", hide_after_validation):
            response = self.client.post(self.url, listing_data(title="Owner stale edit"))
        self.assertEqual(response.status_code, 302)
        self.listing.refresh_from_db()
        self.assertTrue(self.listing.is_hidden)
        self.assertEqual(self.listing.title, "Owner stale edit")
        self.assertEqual(self.audit_messages(), ["Hidden by moderation."])
        self.assert_public_visibility(False)
        self.assert_unrelated_unchanged()

    def test_already_hidden_edit_ignores_forged_protected_fields_then_admin_can_restore(self):
        self.moderate(True)
        created_at = self.listing.created_at
        response = self.client.post(self.url, listing_data(
            title="Edited while hidden", is_hidden="", owner=self.other.pk,
            created_at=timezone.now().isoformat(),
        ))
        self.assertEqual(response.status_code, 302)
        self.listing.refresh_from_db()
        self.assertTrue(self.listing.is_hidden)
        self.assertEqual(self.listing.owner_id, self.owner.pk)
        self.assertEqual(self.listing.created_at, created_at)
        self.assertEqual(self.listing.title, "Edited while hidden")
        self.assert_public_visibility(False)
        self.moderate(False)
        self.assert_public_visibility(True)
        self.assertEqual(self.audit_messages(), ["Hidden by moderation.", "Restored by moderation."])
        self.assert_unrelated_unchanged()

    def test_stale_hidden_owner_post_also_preserves_authorized_restore(self):
        self.moderate(True)
        original = SkillListingForm.is_valid

        def restore_after_validation(form):
            valid = original(form)
            self.assertTrue(valid, form.errors)
            self.assertTrue(form.instance.is_hidden)
            self.moderate(False)
            return valid

        with patch.object(SkillListingForm, "is_valid", restore_after_validation):
            self.assertEqual(self.client.post(self.url, listing_data()).status_code, 302)
        self.listing.refresh_from_db()
        self.assertFalse(self.listing.is_hidden)
        self.assert_public_visibility(True)
        self.assertEqual(self.audit_messages(), ["Hidden by moderation.", "Restored by moderation."])
        self.assert_unrelated_unchanged()

    def test_invalid_edit_preserves_all_fields_and_audit(self):
        self.moderate(True)
        before = SkillListing.objects.filter(pk=self.listing.pk).values().get()
        response = self.client.post(self.url, listing_data(title="x", is_hidden=False))
        self.assertEqual(response.status_code, 200)
        self.assertIn("title", response.context["form"].errors)
        self.assertEqual(SkillListing.objects.filter(pk=self.listing.pk).values().get(), before)
        self.assertEqual(self.audit_messages(), ["Hidden by moderation."])
        self.assert_unrelated_unchanged()

    def test_outsider_guest_and_missing_csrf_cannot_edit_or_restore(self):
        self.moderate(True)
        before = SkillListing.objects.filter(pk=self.listing.pk).values().get()
        self.client.force_login(self.other)
        for method in (self.client.get, self.client.post):
            self.assertEqual(method(self.url, listing_data()).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, listing_data()).status_code, 302)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.owner)
        self.assertEqual(strict.post(self.url, listing_data()).status_code, 403)
        self.assertEqual(SkillListing.objects.filter(pk=self.listing.pk).values().get(), before)
        self.assertEqual(self.audit_messages(), ["Hidden by moderation."])
        self.assert_unrelated_unchanged()
