"""Request-list presentation contracts; transitions remain in existing services."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import resolve, reverse

from core.test_shared_ui import InterfaceDocument
from skills.models import SkillListing
from skills.tests import listing_data
from barters.models import BarterRequest
from barters.services import create_barter_request, transition_barter_request


class RequestPresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.member = User.objects.create_user(username='exchange_member')
        cls.other = User.objects.create_user(username='exchange_partner')
        cls.outsider = User.objects.create_user(username='exchange_outsider')
        cls.own_skill = SkillListing.objects.create(owner=cls.member, **listing_data(title='Watercolour for beginners'))
        cls.other_skill = SkillListing.objects.create(owner=cls.other, **listing_data(title='Practical Python'))
        cls.requests = {}
        for direction in ['incoming', 'outgoing']:
            sender = cls.other if direction == 'incoming' else cls.member
            skill = cls.own_skill if direction == 'incoming' else cls.other_skill
            offered = cls.other_skill if direction == 'incoming' else cls.own_skill
            for status in ['accepted', 'rejected', 'cancelled', 'pending']:
                request = create_barter_request(sender=sender, requested_skill=skill, offered_skill=offered,
                    message=f'{direction} {status} message. A thoughtful skill exchange.')
                if status != 'pending':
                    actor = sender if status == 'cancelled' else skill.owner
                    transition_barter_request(request_id=request.pk, actor=actor, status=status)
                    request.refresh_from_db()
                cls.requests[direction, status] = request
        cls.foreign = create_barter_request(sender=cls.outsider, requested_skill=cls.other_skill,
            message='Unrelated private request must never leak.')

    def setUp(self):
        self.client.force_login(self.member)

    def test_real_summary_sections_statuses_and_ownership(self):
        response = self.client.get('/barters/', {'user_id': self.outsider.pk})
        self.assertContains(response, '8<span>requests in your space</span>')
        self.assertEqual(len(response.context['incoming_requests']), 4)
        self.assertEqual(len(response.context['outgoing_requests']), 4)
        self.assertNotContains(response, self.foreign.message)
        for status in BarterRequest.Status.values:
            self.assertContains(response, f'data-status="{status}"', count=2)
        for direction in ['incoming', 'outgoing']:
            self.assertContains(response, f'id="{direction}"')
            for status in BarterRequest.Status.values:
                self.assertContains(response, self.requests[direction, status].message)
        self.assertIn('no-store', response.headers['Cache-Control'])
        doc = InterfaceDocument(response)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))

    def test_only_correct_pending_actions_are_post_forms_with_csrf(self):
        for actor in [self.member, self.other]:
            self.client.force_login(actor)
            response = self.client.get('/barters/')
            doc = InterfaceDocument(response)
            forms = {form.get('action'): form for form in doc.forms}
            hrefs = [link.get('href') for link in doc.links]
            for (direction, status), request in self.requests.items():
                for action in ['accept', 'reject', 'cancel']:
                    url = reverse('barters:' + action, args=[request.pk])
                    allowed = status == 'pending' and (actor.pk == request.sender_id if action == 'cancel' else actor.pk == request.recipient_id)
                    self.assertEqual(url in forms, allowed)
                    self.assertNotIn(url, hrefs)
                    if allowed:
                        self.assertEqual(forms[url]['method'], 'post')
                for action in ['chat', 'sessions']:
                    self.assertEqual(reverse('barters:' + action, args=[request.pk]) in hrefs, status == 'accepted')
            self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_csrf_get_restrictions_and_unauthorized_actions_remain_enforced(self):
        request = self.requests['incoming', 'pending']
        url = reverse('barters:accept', args=[request.pk])
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.member)
        self.assertEqual(protected.post(url).status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.outsider)
        for name in ['accept', 'reject', 'cancel', 'chat', 'sessions']:
            url = reverse('barters:' + name, args=[request.pk])
            response = self.client.post(url) if name in ['accept', 'reject', 'cancel'] else self.client.get(url)
            self.assertIn(response.status_code, [403, 404])
        request.refresh_from_db()
        self.assertEqual(request.status, 'pending')

    def test_existing_post_workflows_and_terminal_replay_protection(self):
        request = self.requests['incoming', 'pending']
        self.assertRedirects(self.client.post(reverse('barters:accept', args=[request.pk])), '/barters/')
        response = self.client.get('/barters/')
        self.assertContains(response, 'href="' + reverse('barters:sessions', args=[request.pk]) + '">Sessions &amp; completion</a>')
        self.assertEqual(self.client.get(reverse('barters:chat', args=[request.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('barters:sessions', args=[request.pk])).status_code, 200)
        self.assertEqual(self.client.post(reverse('barters:reject', args=[request.pk])).status_code, 409)

    def test_hidden_skill_links_follow_existing_visibility_rules(self):
        SkillListing.objects.filter(pk=self.other_skill.pk).update(is_hidden=True)
        response = self.client.get('/barters/')
        self.assertNotContains(response, 'href="' + self.other_skill.get_absolute_url() + '"')
        self.assertContains(response, 'href="' + self.own_skill.get_absolute_url() + '"')
        self.assertContains(response, '(listing hidden)')

    def test_empty_sections_and_guest_access(self):
        empty = get_user_model().objects.create_user(username='empty_exchange')
        self.client.force_login(empty)
        response = self.client.get('/barters/')
        for text in ['0<span>requests in your space</span>', 'No incoming requests yet.',
                     'No outgoing requests yet.', 'Your next exchange starts with curiosity.']:
            self.assertContains(response, text)
        self.assertContains(response, 'href="/skills/"')
        self.assertNotContains(response, 'class="br-request-card')
        self.client.logout()
        self.assertRedirects(self.client.get('/barters/'), '/login/?next=/barters/', fetch_redirect_response=False)

    def test_scoped_assets_links_and_html_escaping(self):
        request = self.requests['incoming', 'pending']
        BarterRequest.objects.filter(pk=request.pk).update(message='<script>untrusted request</script>')
        response = self.client.get('/barters/')
        self.assertContains(response, '&lt;script&gt;untrusted request&lt;/script&gt;')
        self.assertNotContains(response, '<script>untrusted request</script>')
        self.assertContains(response, '/static/css/barter-requests.css')
        for path in ['/dashboard/', '/profile/', '/skills/', '/wallet/', '/notifications/',
                     reverse('barters:chat', args=[self.requests['incoming', 'accepted'].pk]),
                     reverse('barters:sessions', args=[self.requests['incoming', 'accepted'].pk])]:
            self.assertNotContains(self.client.get(path), '/static/css/barter-requests.css')
        for link in InterfaceDocument(response).links:
            href = link.get('href', '')
            if href.startswith('/'):
                resolve(href.split('?')[0].split('#')[0])
