from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .forms import SkillSearchForm
from .models import SkillListing


User = get_user_model()


class SkillSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="teacher", email="teacher@example.com")
        cls.other = User.objects.create_user(username="privateownerword", email="private@example.com")
        cls.python = SkillListing.objects.create(
            owner=cls.owner, title="Python programming", category="technology",
            description="Build web applications and learn clean code.",
            proficiency_level="advanced", availability_status="available",
        )
        cls.web = SkillListing.objects.create(
            owner=cls.other, title="Web development mentoring", category="technology",
            description="Learn practical PYTHON through small projects.",
            proficiency_level="intermediate", availability_status="limited",
        )
        cls.art = SkillListing.objects.create(
            owner=cls.owner, title="Watercolour painting", category="design",
            description="Learn colour mixing and composition.",
            proficiency_level="beginner", availability_status="available",
        )
        cls.music = SkillListing.objects.create(
            owner=cls.other, title="Acoustic guitar lessons", category="music",
            description="Practice chords, rhythm and songs.",
            proficiency_level="advanced", availability_status="unavailable",
        )
        cls.logo = SkillListing.objects.create(
            owner=cls.other, title="Python logo design", category="design",
            description="Create branding for your favourite language.",
            proficiency_level="advanced", availability_status="available",
        )
        cls.cooking = SkillListing.objects.create(
            owner=cls.owner, title="Home cooking basics", category="home",
            description="Simple meals and kitchen techniques.",
            proficiency_level="beginner", availability_status="limited",
        )

    def results(self, **params):
        response = self.client.get(reverse("skills:list"), params)
        self.assertEqual(response.status_code, 200)
        return response, list(response.context["listings"])

    def test_no_parameters_returns_all_listings(self):
        response, listings = self.results()
        self.assertEqual(len(listings), 6)
        self.assertFalse(response.context["filters_active"])
        self.assertContains(response, "6 skills found.")

    def test_keyword_matches_title_substrings_case_insensitively(self):
        for query in ["pYtHoN", "pyth"]:
            with self.subTest(query=query):
                response, listings = self.results(q=query)
                self.assertEqual(set(listings), {self.python, self.web, self.logo})
                self.assertFalse(response.context["search_form"].errors)

    def test_keyword_matches_description(self):
        _, listings = self.results(q="small projects")
        self.assertEqual(listings, [self.web])

    def test_keyword_does_not_search_owner_or_other_fields(self):
        _, listings = self.results(q="privateownerword")
        self.assertEqual(listings, [])

    def test_blank_and_whitespace_keywords_show_all(self):
        for query in ["", "   ", "\t\n"]:
            with self.subTest(query=query):
                response, listings = self.results(q=query)
                self.assertEqual(len(listings), 6)
                self.assertFalse(response.context["filters_active"])

    def test_keyword_is_trimmed_for_search(self):
        response, listings = self.results(q="  Python  ")
        self.assertEqual(set(listings), {self.python, self.web, self.logo})
        self.assertEqual(response.context["search_form"].cleaned_data["q"], "Python")

    def test_category_filter(self):
        _, listings = self.results(category="technology")
        self.assertEqual(set(listings), {self.python, self.web})

    def test_proficiency_filter(self):
        _, listings = self.results(proficiency_level="advanced")
        self.assertEqual(set(listings), {self.python, self.music, self.logo})

    def test_availability_filter_including_unavailable(self):
        for status, expected in [
            ("available", {self.python, self.art, self.logo}),
            ("limited", {self.web, self.cooking}),
            ("unavailable", {self.music}),
        ]:
            with self.subTest(status=status):
                _, listings = self.results(availability_status=status)
                self.assertEqual(set(listings), expected)

    def test_keyword_and_all_filters_are_combined(self):
        _, listings = self.results(q="python", category="technology", proficiency_level="advanced", availability_status="available")
        self.assertEqual(listings, [self.python])

    def test_combined_filters_can_match_description(self):
        _, listings = self.results(q="python", category="technology", availability_status="limited")
        self.assertEqual(listings, [self.web])

    def test_filters_combine_without_keyword(self):
        _, listings = self.results(category="design", proficiency_level="advanced", availability_status="available")
        self.assertEqual(listings, [self.logo])

    def test_no_matches_has_help_and_clear_action(self):
        response, listings = self.results(q="unlisted subject")
        self.assertEqual(listings, [])
        self.assertContains(response, "No matching skills")
        self.assertContains(response, "Try a different keyword or fewer filters")
        self.assertContains(response, "0 skills found.")
        self.assertContains(response, '<a class="btn btn-primary" href="/skills/">Clear Filters</a>', html=True)
        _, listings = self.results()
        self.assertEqual(len(listings), 6)

    def test_incompatible_valid_filters_return_no_matches(self):
        response, listings = self.results(category="technology", proficiency_level="expert")
        self.assertEqual(listings, [])
        self.assertContains(response, "No matching skills")
        self.assertFalse(response.context["search_form"].errors)

    def test_values_are_retained_after_submission(self):
        params = {"q": "Python", "category": "technology", "proficiency_level": "advanced", "availability_status": "available"}
        response, _ = self.results(**params)
        form = response.context["search_form"]
        for name, value in params.items():
            self.assertEqual(form[name].value(), value)
        self.assertContains(response, 'value="Python"')
        for value in ["technology", "advanced", "available"]:
            self.assertContains(response, f'value="{value}" selected')
        self.assertContains(response, 'method="get"')

    def test_filter_options_come_from_existing_model_choices(self):
        form = SkillSearchForm()
        for field, choices in [
            ("category", SkillListing.Category.choices),
            ("proficiency_level", SkillListing.Proficiency.choices),
            ("availability_status", SkillListing.Availability.choices),
        ]:
            self.assertEqual(list(form.fields[field].choices)[1:], choices)

    def test_invalid_filter_values_show_errors_and_no_results(self):
        for field in ["category", "proficiency_level", "availability_status"]:
            with self.subTest(field=field):
                response, listings = self.results(q="Python", **{field: "not-a-valid-choice"})
                self.assertEqual(listings, [])
                self.assertIn(field, response.context["search_form"].errors)
                self.assertEqual(response.context["search_form"]["q"].value(), "Python")
                self.assertContains(response, "Please correct your search or filters.")

    def test_overlong_and_null_character_keywords_are_rejected(self):
        for query in ["x" * 201, "bad\x00query"]:
            with self.subTest(length=len(query)):
                response, listings = self.results(q=query)
                self.assertEqual(listings, [])
                self.assertIn("q", response.context["search_form"].errors)

    def test_unknown_parameters_cannot_control_queryset_or_ordering(self):
        _, listings = self.results(owner=self.owner.pk, owner_id=self.owner.pk, order_by="owner__password", category__in="music", unused="ignored")
        self.assertEqual(len(listings), 6)
        self.assertEqual(listings, list(SkillListing.objects.order_by("-created_at", "-pk")))

    def test_repeated_parameters_have_predictable_last_value(self):
        response = self.client.get(reverse("skills:list") + "?category=design&category=technology&q=python")
        self.assertEqual(set(response.context["listings"]), {self.python, self.web})
        self.assertEqual(response.context["search_form"]["category"].value(), "technology")

    def test_query_values_are_html_escaped(self):
        query = '\"><script>alert(1)</script>'
        response, listings = self.results(q=query)
        self.assertEqual(listings, [])
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(response, "<script>alert(1)</script>")

    def test_sql_like_wildcards_are_treated_as_literal_text(self):
        percent = SkillListing.objects.create(owner=self.owner, title="100% handmade crafts", category="crafts", description="Make useful objects by hand.", proficiency_level="advanced")
        underscore = SkillListing.objects.create(owner=self.owner, title="Score_keeping basics", category="other", description="Learn to keep scores at games.", proficiency_level="beginner")
        for query, expected in [("%", percent), ("_", underscore)]:
            with self.subTest(query=query):
                _, listings = self.results(q=query)
                self.assertEqual(listings, [expected])

    def test_sql_looking_input_does_not_broaden_results(self):
        _, listings = self.results(q="' OR 1=1 --")
        self.assertEqual(listings, [])
        self.assertEqual(SkillListing.objects.count(), 6)

    def test_newest_first_with_stable_tie_breaker(self):
        now = timezone.now()
        SkillListing.objects.all().update(created_at=now)
        _, listings = self.results()
        self.assertEqual([listing.pk for listing in listings], sorted(SkillListing.objects.values_list("pk", flat=True), reverse=True))
        SkillListing.objects.filter(pk=self.python.pk).update(created_at=now + timedelta(days=1))
        _, listings = self.results(q="python")
        self.assertEqual(listings[0], self.python)

    def test_render_including_owners_and_result_count_uses_one_query(self):
        for params in [{}, {"q": "python", "category": "technology"}]:
            with self.subTest(params=params), self.assertNumQueries(1):
                response = self.client.get(reverse("skills:list"), params)
                self.assertEqual(response.status_code, 200)

    def test_search_is_public_and_does_not_grant_edit_or_delete_access(self):
        response, listings = self.results(q="python")
        self.assertIn(self.python, listings)
        self.assertNotContains(response, self.owner.email)
        self.assertEqual(self.client.get(reverse("skills:edit", args=[self.python.pk])).status_code, 302)
        self.client.force_login(self.other)
        for route in ["skills:edit", "skills:delete"]:
            url = reverse(route, args=[self.python.pk])
            self.assertEqual(self.client.get(url, {"q": "python", "owner_id": self.other.pk}).status_code, 404)
            self.assertEqual(self.client.post(url, {"owner": self.other.pk, "title": "Attempted takeover"}).status_code, 404)
        self.python.refresh_from_db()
        self.assertEqual(self.python.title, "Python programming")
        self.assertEqual(self.python.owner, self.owner)

    def test_search_parameters_cannot_broaden_my_skills(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse("skills:my_skills"), {"owner_id": self.other.pk, "q": "python"})
        self.assertEqual(set(response.context["listings"]), {self.python, self.art, self.cooking})

    def test_search_get_and_rejected_post_do_not_modify_listings(self):
        before = list(SkillListing.objects.order_by("pk").values())
        self.results(q="python", availability_status="limited")
        self.assertEqual(self.client.post(reverse("skills:list"), {"q": "python"}).status_code, 405)
        self.assertEqual(list(SkillListing.objects.order_by("pk").values()), before)
