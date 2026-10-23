"""Guest homepage contracts against real PostgreSQL fixtures and existing routes."""
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.urls import resolve, reverse
from django.utils.html import escape

from skills.models import SkillListing
from skills.tests import listing_data


class HomeDocument(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.links, self.ids, self.h1_count = [], [], 0
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs.get("href", ""))
        if attrs.get("id"):
            self.ids.append(attrs["id"])
        if tag == "h1":
            self.h1_count += 1


class GuestHomepageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username="homepage_owner")

    def skill(self, **overrides):
        return SkillListing.objects.create(owner=self.owner, **listing_data(**overrides))

    def test_guest_has_one_heading_real_ctas_and_valid_local_anchors(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(connection.vendor, "postgresql")
        doc = HomeDocument(response)
        self.assertEqual(doc.h1_count, 1)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))
        for path in ["/skills/", "/login/", "/register/"]:
            self.assertIn(path, doc.links)
            self.assertEqual(self.client.get(path).status_code, 200)
        for link in doc.links:
            target = urlsplit(link)
            self.assertFalse(target.scheme)
            if target.path:
                resolve(target.path)
            if target.fragment:
                self.assertIn(target.fragment, doc.ids)

    def test_category_links_use_existing_choices_and_filter_destinations(self):
        doc = HomeDocument(self.client.get("/"))
        for category in ["technology", "design", "languages"]:
            target = reverse("skills:list") + "?category=" + category
            self.assertIn(target, doc.links)
            response = self.client.get(target)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context["search_form"]["category"].value(), category)

    def test_guest_assets_and_component_variants_stay_on_guest_homepage(self):
        response = self.client.get("/")
        self.assertContains(response, "guest-home")
        self.assertContains(response, "/static/css/homepage.css")
        self.assertContains(response, "/static/js/homepage.js")
        self.assertContains(response, "data-home-menu")
        self.assertContains(response, "data-home-theme-toggle")
        self.assertContains(response, "/static/img/home-exchange.svg")
        for path in ["/login/", "/register/", "/skills/"]:
            with self.subTest(path=path):
                other = self.client.get(path)
                self.assertNotContains(other, "/static/css/homepage.css")
                self.assertNotContains(other, "data-home-menu")
                self.assertTemplateUsed(other, "ui/navigation.html")

    def test_signed_in_home_retains_original_content_navigation_and_post_logout(self):
        self.client.force_login(self.owner)
        response = self.client.get("/")
        self.assertContains(response, "Someone’s next")
        self.assertContains(response, reverse("skills:add"))
        self.assertContains(response, 'action="/logout/"')
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertNotContains(response, "/static/css/homepage.css")
        self.assertNotContains(response, "/static/js/homepage.js")
        self.assertTemplateUsed(response, "ui/navigation.html")
        self.assertTemplateUsed(response, "ui/footer.html")
        self.assertTemplateNotUsed(response, "core/_guest_home.html")

    def test_only_newest_three_visible_listings_appear(self):
        oldest = self.skill(title="Oldest skill sentinel")
        recent = [self.skill(title=f"Visible recent skill {n}") for n in range(3)]
        hidden = self.skill(title="Hidden skill sentinel", is_hidden=True)
        response = self.client.get("/")
        self.assertEqual([s.pk for s in response.context["featured_listings"]], [s.pk for s in reversed(recent)])
        for skill in recent:
            self.assertContains(response, skill.title)
            self.assertContains(response, skill.get_absolute_url())
        self.assertNotContains(response, oldest.title)
        self.assertNotContains(response, hidden.title)

    def test_empty_listings_have_an_honest_actionable_empty_state(self):
        self.skill(is_hidden=True)
        response = self.client.get("/")
        self.assertContains(response, "No skills have been shared here yet.")
        self.assertContains(response, "Be the first to share")
        self.assertNotContains(response, '<article class="home-listing"')
        self.assertContains(response, "An illustration, not a live listing.")

    def test_untrusted_listing_content_is_escaped_and_long_titles_are_preserved(self):
        skill = self.skill(title="<script>alert('title')</script>" + "W" * 80,
                          description="<script>alert('description')</script> Real shared knowledge.")
        response = self.client.get("/")
        self.assertContains(response, escape(skill.title))
        self.assertContains(response, "&lt;script&gt;")
        self.assertContains(response, "W" * 80)
        self.assertNotContains(response, "<script>alert(")

    def test_inactive_owner_is_not_given_an_unavailable_public_profile_link(self):
        skill = self.skill()
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])
        response = self.client.get("/")
        self.assertContains(response, skill.title)
        self.assertContains(response, "Account inactive")
        self.assertNotContains(response, reverse("reviews:profile", args=[self.owner.pk]))

    def test_listing_statuses_and_proficiency_are_actual_model_values(self):
        skill = self.skill(availability_status=SkillListing.Availability.LIMITED,
                           proficiency_level=SkillListing.Proficiency.EXPERT)
        response = self.client.get("/")
        self.assertContains(response, skill.get_availability_status_display())
        self.assertContains(response, skill.get_proficiency_level_display())

    def test_listing_owner_data_uses_the_existing_join_without_per_card_queries(self):
        for n in range(3):
            self.skill(title=f"Shared skill {n}")
        with self.assertNumQueries(1):
            response = self.client.get("/")
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, self.owner.username)
