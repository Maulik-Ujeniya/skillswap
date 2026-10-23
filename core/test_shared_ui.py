"""Shared interface contracts: real data, authentication and presentation scope."""
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import resolve, reverse

from barters.models import BarterRequest
from notifications.models import Notification
from skills.tests import listing_data
from skills.models import SkillListing


class InterfaceDocument(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.links, self.ids, self.labels, self.controls, self.forms = [], [], [], [], []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag == 'a':
            self.links.append(attrs)
        if tag == 'label':
            self.labels.append(attrs.get('for'))
        if tag in {'input', 'select', 'textarea'} and attrs.get('type') != 'hidden':
            self.controls.append(attrs)
        if tag == 'form':
            self.forms.append(attrs)


class SharedInterfaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = get_user_model().objects.create_user(username='shared_member', email='private-member@example.com', password='Test-only-passphrase!15B')
        cls.other = get_user_model().objects.create_user(username='shared_other', email='private-other@example.com')
        cls.staff = get_user_model().objects.create_user(username='shared_staff', is_staff=True)
        cls.skill = SkillListing.objects.create(owner=cls.member, **listing_data())
        cls.request = BarterRequest.objects.create(sender=cls.other, recipient=cls.member, requested_skill=cls.skill, message='Private request content')
        Notification.objects.create(recipient=cls.member, event_type='barter_received', event_key='shared-ui:member', message='Private notification content', destination=reverse('barters:my_requests'), barter=cls.request)

    def test_shared_visual_assets_are_scoped_away_from_guest_homepage_and_management(self):
        for path in ['/login/', '/register/', '/skills/']:
            response = self.client.get(path)
            self.assertContains(response, 'platform-site')
            self.assertContains(response, '/static/css/components.css')
            self.assertContains(response, '/static/js/interface.js')
            self.assertContains(response, 'data-site-theme-toggle')
        homepage = self.client.get('/')
        self.assertNotContains(homepage, '/static/css/components.css')
        self.assertContains(homepage, '/static/js/interface.js')
        self.assertContains(homepage, '/static/css/homepage.css')
        self.client.force_login(self.staff)
        management = self.client.get('/management/')
        self.assertEqual(management.status_code, 200)
        self.assertNotContains(management, '/static/css/components.css')
        self.assertNotContains(management, '/static/js/interface.js')

    def test_page_specific_styles_are_only_loaded_for_auth_and_dashboard(self):
        for path in ['/login/', '/register/']:
            self.assertContains(self.client.get(path), '/static/css/member.css')
        self.client.force_login(self.member)
        self.assertContains(self.client.get('/dashboard/'), '/static/css/member.css')
        for path in ['/skills/', '/barters/', '/wallet/', '/notifications/', '/profile/']:
            self.assertNotContains(self.client.get(path), '/static/css/member.css')

    def test_guest_navigation_uses_existing_login_and_registration_destinations(self):
        response = self.client.get('/login/')
        doc = InterfaceDocument(response)
        hrefs = [link.get('href') for link in doc.links]
        for target in ['/skills/', '/login/', '/register/']:
            self.assertIn(target, hrefs)
        self.assertNotIn('/management/', hrefs)
        self.assertNotIn('/profile/', hrefs)
        self.assertFalse(any(form.get('action') == '/logout/' for form in doc.forms))
        self.assertTrue(any(link.get('href') == '/login/' and link.get('aria-current') == 'page' for link in doc.links))

    def test_member_navigation_is_role_aware_and_logout_remains_post_with_csrf(self):
        for actor in [self.member, self.staff]:
            self.client.force_login(actor)
            response = self.client.get('/dashboard/')
            doc = InterfaceDocument(response)
            hrefs = [link.get('href') for link in doc.links]
            self.assertEqual('/management/' in hrefs, actor.is_staff)
            self.assertIn('/profile/', hrefs)
            self.assertIn('/profile/edit/', hrefs)
            logout = [form for form in doc.forms if form.get('action') == '/logout/']
            self.assertEqual(len(logout), 1)
            self.assertEqual(logout[0].get('method'), 'post')
            self.assertContains(response, 'csrfmiddlewaretoken')
            self.assertContains(response, 'data-site-menu')

    def test_active_navigation_matches_current_destination_without_false_explore_highlight(self):
        self.client.force_login(self.member)
        for path in ['/dashboard/', '/notifications/', '/barters/', '/skills/', '/skills/my/', '/profile/edit/']:
            doc = InterfaceDocument(self.client.get(path))
            current = [link.get('href') for link in doc.links if link.get('aria-current') == 'page']
            self.assertIn(path, current)
            if path == '/skills/my/':
                self.assertNotIn('/skills/', current)

    def test_auth_errors_keep_accessible_labels_associations_next_and_csrf(self):
        for path, data in [('/login/?next=/dashboard/', {'username':'', 'password':''}), ('/register/', {'username':'', 'email':'bad', 'password1':'short', 'password2':'different'})]:
            response = self.client.post(path, data)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'role="alert"')
            self.assertContains(response, 'csrfmiddlewaretoken')
            doc = InterfaceDocument(response)
            self.assertEqual(len(doc.ids), len(set(doc.ids)))
            for control in doc.controls:
                self.assertIn(control['id'], doc.labels)
                for reference in control.get('aria-describedby', '').split():
                    self.assertIn(reference, doc.ids)
        self.assertContains(self.client.get('/login/?next=/dashboard/'), 'name="next" value="/dashboard/"')

    def test_real_authentication_redirects_to_dashboard_and_rejects_external_next(self):
        response = self.client.post('/login/?next=https://example.invalid/', {'username':self.member.username, 'password':'Test-only-passphrase!15B'})
        self.assertRedirects(response, '/dashboard/')
        self.assertContains(self.client.get('/dashboard/'), 'Hello, shared_member.')

    def test_csrf_still_protects_auth_forms_and_member_logout(self):
        browser = Client(enforce_csrf_checks=True)
        for path in ['/login/', '/register/']:
            self.assertEqual(browser.post(path, {}).status_code, 403)
        browser.force_login(self.member)
        browser.get('/dashboard/')
        self.assertEqual(browser.get('/logout/').status_code, 405)
        self.assertEqual(browser.post('/logout/').status_code, 403)
        response = browser.post('/logout/', {'csrfmiddlewaretoken':browser.cookies['csrftoken'].value})
        self.assertRedirects(response, '/')
        self.assertRedirects(browser.get('/dashboard/'), '/login/?next=/dashboard/')

    def test_dashboard_data_and_private_information_are_user_scoped(self):
        self.client.force_login(self.member)
        response = self.client.get('/dashboard/')
        self.assertEqual(response.context['skill_count'], 1)
        self.assertEqual(response.context['barter_counts']['incoming_pending'], 1)
        self.assertEqual(response.context['wallet_balance'], self.member.wallet.balance)
        self.assertContains(response, '1 unread')
        for private in [self.member.email, self.other.email, 'Private request content', 'Private notification content']:
            self.assertNotContains(response, private)
        self.client.force_login(self.other)
        other = self.client.get('/dashboard/')
        self.assertEqual(other.context['skill_count'], 0)
        self.assertContains(other, '0 unread')

    def test_dashboard_links_and_same_page_anchors_have_existing_destinations(self):
        self.client.force_login(self.member)
        doc = InterfaceDocument(self.client.get('/dashboard/'))
        for link in doc.links:
            target = urlsplit(link['href'])
            self.assertFalse(target.scheme)
            if target.path:
                resolve(target.path)
            elif target.fragment:
                self.assertIn(target.fragment, doc.ids)

    def test_shared_header_and_footer_are_reused_on_all_member_screens(self):
        self.client.force_login(self.member)
        for path in ['/dashboard/', '/profile/', '/skills/', '/barters/', '/wallet/', '/notifications/']:
            response = self.client.get(path)
            self.assertTemplateUsed(response, 'ui/navigation.html')
            self.assertTemplateUsed(response, 'ui/footer.html')
            self.assertContains(response, 'aria-label="Discover SkillSwap"')
            self.assertContains(response, 'href="#main-content"')
