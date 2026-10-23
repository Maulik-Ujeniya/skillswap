"""Dashboard-only composition and navigation regression coverage."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse, resolve

from core.test_shared_ui import InterfaceDocument


class DashboardCompositionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = get_user_model().objects.create_user(username='bento_member')
        cls.other = get_user_model().objects.create_user(username='bento_other')

    def setUp(self):
        self.client.force_login(self.member)

    def test_dashboard_has_distinct_accessible_activity_regions(self):
        response = self.client.get(reverse('accounts:dashboard'))
        doc = InterfaceDocument(response)
        for heading in ['db-welcome', 'dashboard-wallet', 'dashboard-requests',
                        'dashboard-skills', 'dashboard-notifications',
                        'dashboard-sessions', 'db-profile-heading']:
            self.assertIn(heading, doc.ids)
            self.assertContains(response, f'aria-labelledby="{heading}"')
        self.assertContains(response, 'db-bento')
        self.assertContains(response, 'db-agenda')
        self.assertContains(response, 'db-exchange" aria-hidden="true"')
        self.assertEqual(len(doc.ids), len(set(doc.ids)))

    def test_dashboard_only_asset_does_not_restyle_other_screens(self):
        self.assertContains(self.client.get('/dashboard/'), '/static/css/dashboard.css')
        for path in ['/', '/skills/', '/wallet/', '/notifications/', '/profile/', '/login/']:
            self.assertNotContains(self.client.get(path), '/static/css/dashboard.css')

    def test_every_dashboard_navigation_target_resolves_and_no_fake_actions(self):
        response = self.client.get('/dashboard/')
        doc = InterfaceDocument(response)
        for link in doc.links:
            href = link.get('href', '')
            if href.startswith('#'):
                self.assertIn(href[1:], doc.ids)
                continue
            self.assertTrue(href.startswith('/'), href)
            resolve(href.split('#')[0])
        self.assertNotContains(response, 'href="#"')
        self.assertNotContains(response, 'onclick=')
        self.assertContains(response, 'class="btn btn-primary" href="/skills/"', html=False)
        self.assertContains(response, 'class="btn btn-outline-primary" href="/skills/add/"', html=False)

    def test_new_composition_keeps_real_empty_states_and_is_private(self):
        response = self.client.get('/dashboard/')
        self.assertContains(response, 'Hello, bento_member.')
        self.assertContains(response, 'Your wallet: 5 credits')
        self.assertContains(response, '0 upcoming confirmed sessions.')
        self.assertContains(response, '0 unread')
        self.assertContains(response, "You haven't listed a skill yet.")
        self.assertNotContains(response, 'bento_other')
        self.assertFalse(response.context['upcoming_sessions'])
        self.client.logout()
        self.assertRedirects(self.client.get('/dashboard/'), '/login/?next=/dashboard/', fetch_redirect_response=False)
