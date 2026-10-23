from datetime import timedelta

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .forms import SkillListingForm
from .models import SkillListing


User = get_user_model()


def listing_data(**overrides):
    return {
        "title": "Python programming lessons",
        "category": SkillListing.Category.TECHNOLOGY,
        "description": "I can teach Python fundamentals and help you build your first project.",
        "proficiency_level": SkillListing.Proficiency.ADVANCED,
        "availability_status": SkillListing.Availability.AVAILABLE,
        **overrides,
    }


class SkillListingModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="teacher")

    def test_relationship_timestamps_and_string_representation(self):
        listing = SkillListing.objects.create(owner=self.user, **listing_data())
        self.assertEqual(str(listing), listing.title)
        self.assertEqual(self.user.skill_listings.get(), listing)
        self.assertIsNotNone(listing.created_at)
        self.assertIsNotNone(listing.updated_at)
        self.assertEqual(listing.get_absolute_url(), reverse("skills:detail", args=[listing.pk]))

    def test_availability_defaults_to_available(self):
        data = listing_data()
        data.pop("availability_status")
        listing = SkillListing.objects.create(owner=self.user, **data)
        self.assertEqual(listing.availability_status, SkillListing.Availability.AVAILABLE)

    def test_model_rejects_invalid_choices_and_blank_text(self):
        for field, value in [("category", "invented"), ("proficiency_level", "invented"), ("availability_status", "invented"), ("title", "   "), ("description", " " * 20)]:
            with self.subTest(field=field):
                listing = SkillListing(owner=self.user, **listing_data(**{field: value}))
                with self.assertRaises(ValidationError) as caught:
                    listing.full_clean()
                self.assertIn(field, caught.exception.message_dict)

    def test_deleting_listing_preserves_owner_and_profile(self):
        listing = SkillListing.objects.create(owner=self.user, **listing_data())
        profile_id = self.user.profile.pk
        listing.delete()
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        self.assertEqual(User.objects.get(pk=self.user.pk).profile.pk, profile_id)

    def test_admin_registration_and_readonly_timestamps(self):
        self.assertIn(SkillListing, admin.site._registry)
        model_admin = admin.site._registry[SkillListing]
        self.assertIn("created_at", model_admin.readonly_fields)
        self.assertIn("updated_at", model_admin.readonly_fields)


class SkillListingFormTests(TestCase):
    def test_valid_form(self):
        form = SkillListingForm(data=listing_data())
        self.assertTrue(form.is_valid(), form.errors)

    def test_required_fields(self):
        form = SkillListingForm(data={})
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"title", "category", "description", "proficiency_level", "availability_status"})

    def test_text_length_validation(self):
        for field, value in [("title", "ab"), ("title", "x" * 121), ("description", "too short"), ("description", "x" * 3001)]:
            with self.subTest(field=field, length=len(value)):
                form = SkillListingForm(data=listing_data(**{field: value}))
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_whitespace_only_values_rejected(self):
        form = SkillListingForm(data=listing_data(title=" " * 10, description="\n" * 20))
        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)
        self.assertIn("description", form.errors)

    def test_invalid_choices_rejected(self):
        for field in ["category", "proficiency_level", "availability_status"]:
            with self.subTest(field=field):
                form = SkillListingForm(data=listing_data(**{field: "invented"}))
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_text_is_trimmed_and_owner_and_timestamps_are_not_editable(self):
        form = SkillListingForm(data=listing_data(title="  Python lessons  "))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["title"], "Python lessons")
        self.assertNotIn("owner", form.fields)
        self.assertNotIn("created_at", form.fields)
        self.assertNotIn("updated_at", form.fields)


class SkillListingViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="owner", email="owner@example.com")
        cls.other = User.objects.create_user(username="another", email="another@example.com")
        cls.listing = SkillListing.objects.create(owner=cls.owner, **listing_data())
        cls.other_listing = SkillListing.objects.create(owner=cls.other, **listing_data(title="Guitar for beginners", category=SkillListing.Category.MUSIC))

    def setUp(self):
        self.client.force_login(self.owner)

    def test_public_users_can_view_list_and_details_without_owner_actions(self):
        guest = Client()
        response = guest.get(reverse("skills:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.listing.title)
        self.assertContains(response, self.other_listing.title)
        self.assertTemplateUsed(response, "skills/skill_list.html")
        response = guest.get(self.listing.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.listing.description)
        self.assertContains(response, "Advanced")
        self.assertContains(response, "Available")
        self.assertNotContains(response, 'href="' + reverse("skills:edit", args=[self.listing.pk]) + '"')
        self.assertNotContains(response, 'href="' + reverse("skills:delete", args=[self.listing.pk]) + '"')
        self.assertNotContains(response, self.owner.email)

    def test_my_skills_contains_only_owned_listings(self):
        response = self.client.get(reverse("skills:my_skills"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["listings"]), [self.listing])
        self.assertNotContains(response, self.other_listing.title)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_empty_my_skills_and_public_list_are_helpful(self):
        SkillListing.objects.all().delete()
        self.assertContains(self.client.get(reverse("skills:my_skills")), "Add your first skill")
        self.assertContains(Client().get(reverse("skills:list")), "No skills have been listed yet.")

    def test_add_get_and_successful_creation_uses_authenticated_owner(self):
        response = self.client.get(reverse("skills:add"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        response = self.client.post(reverse("skills:add"), listing_data(owner=self.other.pk, owner_id=self.other.pk, created_at="2000-01-01", updated_at="2000-01-01"), follow=True)
        listing = SkillListing.objects.exclude(pk__in=[self.listing.pk, self.other_listing.pk]).get()
        self.assertEqual(listing.owner, self.owner)
        self.assertNotEqual(listing.created_at.year, 2000)
        self.assertRedirects(response, listing.get_absolute_url())
        self.assertContains(response, "Your skill listing has been added.")

    def test_invalid_create_shows_errors_without_creating_listing(self):
        response = self.client.post(reverse("skills:add"), listing_data(title="", category="invalid"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("title", response.context["form"].errors)
        self.assertIn("category", response.context["form"].errors)
        self.assertEqual(SkillListing.objects.count(), 2)

    def test_successful_edit_preserves_owner_creation_time_and_updates_timestamp(self):
        created = self.listing.created_at
        previous_update = timezone.now() - timedelta(days=1)
        SkillListing.objects.filter(pk=self.listing.pk).update(updated_at=previous_update)
        response = self.client.post(reverse("skills:edit", args=[self.listing.pk]), listing_data(
            title="Advanced Python mentoring", category=SkillListing.Category.ACADEMICS,
            description="One-to-one mentoring in Python and computer science.",
            proficiency_level=SkillListing.Proficiency.EXPERT,
            availability_status=SkillListing.Availability.LIMITED,
            owner=self.other.pk, owner_id=self.other.pk,
        ), follow=True)
        self.assertRedirects(response, self.listing.get_absolute_url())
        self.assertContains(response, "Your skill listing has been updated.")
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, "Advanced Python mentoring")
        self.assertEqual(self.listing.category, SkillListing.Category.ACADEMICS)
        self.assertEqual(self.listing.proficiency_level, SkillListing.Proficiency.EXPERT)
        self.assertEqual(self.listing.availability_status, SkillListing.Availability.LIMITED)
        self.assertEqual(self.listing.owner, self.owner)
        self.assertEqual(self.listing.created_at, created)
        self.assertGreater(self.listing.updated_at, previous_update)

    def test_invalid_edit_does_not_change_listing(self):
        response = self.client.post(reverse("skills:edit", args=[self.listing.pk]), listing_data(description="bad"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("description", response.context["form"].errors)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.description, listing_data()["description"])

    def test_get_edit_prefills_form(self):
        response = self.client.get(reverse("skills:edit", args=[self.listing.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.listing.title)
        self.assertEqual(response.context["form"].instance.pk, self.listing.pk)

    def test_delete_get_only_confirms_and_post_removes_owned_listing(self):
        url = reverse("skills:delete", args=[self.listing.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This cannot be undone.")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertTrue(SkillListing.objects.filter(pk=self.listing.pk).exists())
        response = self.client.post(url, follow=True)
        self.assertRedirects(response, reverse("skills:my_skills"))
        self.assertContains(response, "Your skill listing has been deleted.")
        self.assertFalse(SkillListing.objects.filter(pk=self.listing.pk).exists())
        self.assertTrue(SkillListing.objects.filter(pk=self.other_listing.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.owner.pk).exists())
        self.assertTrue(User.objects.get(pk=self.owner.pk).profile)

    def test_guests_cannot_access_private_pages_or_write_listings(self):
        guest = Client()
        urls = [reverse("skills:my_skills"), reverse("skills:add"), reverse("skills:edit", args=[self.listing.pk]), reverse("skills:delete", args=[self.listing.pk])]
        for url in urls:
            with self.subTest(url=url):
                self.assertRedirects(guest.get(url), reverse("accounts:login") + "?next=" + url)
                self.assertEqual(guest.post(url, listing_data(title="Unauthorized change")).status_code, 302)
        self.assertEqual(SkillListing.objects.count(), 2)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, listing_data()["title"])

    def test_other_users_cannot_edit_or_delete_even_by_direct_post(self):
        self.client.force_login(self.other)
        for route in ["skills:edit", "skills:delete"]:
            url = reverse(route, args=[self.listing.pk])
            with self.subTest(route=route):
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, listing_data(title="Attempted takeover", owner=self.other.pk)).status_code, 404)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, listing_data()["title"])
        self.assertEqual(self.listing.owner, self.owner)

    def test_staff_status_does_not_bypass_frontend_ownership(self):
        self.other.is_staff = True
        self.other.is_superuser = True
        self.other.save()
        self.client.force_login(self.other)
        for route in ["skills:edit", "skills:delete"]:
            self.assertEqual(self.client.post(reverse(route, args=[self.listing.pk]), listing_data()).status_code, 404)

    def test_owner_actions_are_visible_only_to_owner(self):
        edit_url = reverse("skills:edit", args=[self.listing.pk])
        delete_url = reverse("skills:delete", args=[self.listing.pk])
        response = self.client.get(self.listing.get_absolute_url())
        self.assertContains(response, 'href="' + edit_url + '"')
        self.assertContains(response, 'href="' + delete_url + '"')
        self.client.force_login(self.other)
        response = self.client.get(self.listing.get_absolute_url())
        self.assertNotContains(response, 'href="' + edit_url + '"')
        self.assertNotContains(response, 'href="' + delete_url + '"')

    def test_missing_listing_returns_404(self):
        for route in ["skills:detail", "skills:edit", "skills:delete"]:
            with self.subTest(route=route):
                self.assertEqual(self.client.get(reverse(route, args=[999999])).status_code, 404)

    def test_csrf_blocks_create_edit_and_delete_without_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        for url in [reverse("skills:add"), reverse("skills:edit", args=[self.listing.pk]), reverse("skills:delete", args=[self.listing.pk])]:
            with self.subTest(url=url):
                self.assertEqual(client.post(url, listing_data()).status_code, 403)
        self.assertEqual(SkillListing.objects.count(), 2)

    def test_valid_csrf_flow_can_create_edit_and_delete(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        client.get(reverse("skills:add"))
        data = listing_data(csrfmiddlewaretoken=client.cookies["csrftoken"].value)
        response = client.post(reverse("skills:add"), data)
        listing = SkillListing.objects.exclude(pk__in=[self.listing.pk, self.other_listing.pk]).get()
        self.assertRedirects(response, listing.get_absolute_url())
        data["title"] = "Edited with a CSRF token"
        response = client.post(reverse("skills:edit", args=[listing.pk]), data)
        self.assertRedirects(response, listing.get_absolute_url())
        listing.refresh_from_db()
        self.assertEqual(listing.title, data["title"])
        response = client.post(reverse("skills:delete", args=[listing.pk]), {"csrfmiddlewaretoken": client.cookies["csrftoken"].value})
        self.assertRedirects(response, reverse("skills:my_skills"))
        self.assertFalse(SkillListing.objects.filter(pk=listing.pk).exists())

    def test_unsupported_http_methods_do_not_mutate_listings(self):
        self.assertEqual(self.client.delete(reverse("skills:delete", args=[self.listing.pk])).status_code, 405)
        self.assertEqual(self.client.post(self.listing.get_absolute_url(), listing_data()).status_code, 405)
        self.assertTrue(SkillListing.objects.filter(pk=self.listing.pk).exists())

    def test_user_content_is_escaped(self):
        self.listing.title = "<script>alert('title')</script>"
        self.listing.description = "<script>alert('description')</script>"
        self.listing.save()
        for url in [self.listing.get_absolute_url(), reverse("skills:list")]:
            with self.subTest(url=url):
                response = Client().get(url)
                self.assertContains(response, "&lt;script&gt;")
                self.assertNotContains(response, "<script>alert(")

    def test_navigation_links_to_skill_pages(self):
        response = self.client.get(reverse("accounts:dashboard"))
        for route in ["skills:list", "skills:my_skills", "skills:add"]:
            self.assertContains(response, 'href="' + reverse(route) + '"')
        response = Client().get(reverse("core:home"))
        self.assertContains(response, 'href="/skills/"')
        self.assertNotContains(response, 'href="/skills/my/"')

    def test_admin_can_inspect_but_cannot_rewrite_another_owners_listing(self):
        self.other.is_staff = True
        self.other.is_superuser = True
        self.other.save()
        self.client.force_login(self.other)
        change_url = reverse("admin:skills_skilllisting_change", args=[self.listing.pk])
        response = self.client.post(change_url, listing_data(title="Unauthorized admin edit"))
        self.assertEqual(response.status_code, 403)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, listing_data()["title"])
        self.assertContains(self.client.get(reverse("admin:skills_skilllisting_changelist")), self.other_listing.title)
        response = self.client.post(reverse("admin:skills_skilllisting_changelist"), {
            "action": "delete_selected", "_selected_action": [self.listing.pk], "post": "yes",
        })
        self.assertTrue(SkillListing.objects.filter(pk=self.listing.pk).exists())

    def test_admin_does_not_create_or_rewrite_listings_outside_owner_workflow(self):
        self.owner.is_staff = True
        self.owner.is_superuser = True
        self.owner.save()
        response = self.client.post(reverse("admin:skills_skilllisting_add"), listing_data(title="Admin-created listing", owner=self.other.pk))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SkillListing.objects.filter(title="Admin-created listing").exists())
        response = self.client.post(reverse("admin:skills_skilllisting_change", args=[self.listing.pk]), listing_data(title="Owner admin update", owner=self.other.pk))
        self.assertEqual(response.status_code, 403)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.title, listing_data()["title"])
        self.assertEqual(self.listing.owner, self.owner)
