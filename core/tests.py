from django.test import TestCase
from django.urls import resolve, reverse


class HomepageTests(TestCase):
    def test_homepage_success(self):
        self.assertEqual(self.client.get(reverse("core:home")).status_code, 200)

    def test_homepage_template(self):
        self.assertTemplateUsed(self.client.get(reverse("core:home")), "core/home.html")

    def test_homepage_branding(self):
        self.assertContains(self.client.get(reverse("core:home")), "SkillSwap")

    def test_admin_route_registered(self):
        self.assertEqual(reverse("admin:index"), "/admin/")
        self.assertEqual(resolve("/admin/").view_name, "admin:index")
