"""Presentation contracts: links, semantics, privacy and real data, not CSS internals."""
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import resolve, reverse

from barters.models import BarterSession
from barters.services import send_barter_message
from barters.tests import make_skill
from reviews.tests import ReviewFixtures
from skills.models import SkillListing


class Document(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.ids, self.controls, self.labels, self.links, self.forms, self.assets = [], [], [], [], [], []
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.append(attrs['id'])
        if tag in {'input', 'select', 'textarea'} and attrs.get('type') != 'hidden':
            self.controls.append(attrs)
        if tag == 'label':
            self.labels.append(attrs.get('for'))
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'form':
            self.forms.append(attrs)
        if tag in {'script', 'link'}:
            asset = attrs.get('src') or attrs.get('href')
            if asset:
                self.assets.append(asset)


class PlatformPresentationTests(ReviewFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.root = get_user_model().objects.create_superuser(username='ui_admin', email='ui@example.com')

    def document(self, response):
        self.assertEqual(response.status_code, 200)
        return Document(response.content.decode())

    def test_all_three_experiences_share_local_assets_without_runtime_cdns(self):
        for user, path in [(None, '/'), (self.sender, '/dashboard/'), (self.root, '/management/')]:
            with self.subTest(path=path):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                doc = self.document(self.client.get(path))
                for asset in doc.assets:
                    self.assertTrue(asset.startswith('/static/'), asset)
                self.assertIn('/static/css/tokens.css', doc.assets)
                self.assertIn('/static/vendor/bootstrap-5.3.3/bootstrap.min.css', doc.assets)

    def test_landing_discovery_uses_only_real_visible_recent_records(self):
        hidden = make_skill(self.recipient, 'Hidden discovery sentinel')
        SkillListing.objects.filter(pk=hidden.pk).update(is_hidden=True)
        newest = make_skill(self.sender, 'Newest actual skill')
        response = self.client.get('/')
        self.assertEqual(list(response.context['featured_listings']), list(SkillListing.objects.filter(is_hidden=False).order_by('-created_at', '-pk')[:3]))
        self.assertContains(response, newest.title)
        self.assertNotContains(response, hidden.title)
        self.assertContains(response, 'An illustration, not a live listing.')

    def test_navigation_is_role_aware_and_logout_retains_post_and_csrf(self):
        for user in [None, self.sender, self.root]:
            self.client.logout()
            if user:
                self.client.force_login(user)
            response = self.client.get('/')
            doc = self.document(response)
            self.assertIn('/skills/', doc.links)
            self.assertEqual('/management/' in doc.links, bool(user and user.is_staff))
            if user:
                logout = [f for f in doc.forms if f.get('action') == '/logout/']
                self.assertEqual(len(logout), 1)
                self.assertEqual(logout[0]['method'], 'post')
                self.assertContains(response, 'csrfmiddlewaretoken')
            else:
                self.assertIn('/login/', doc.links)
                self.assertIn('/register/', doc.links)
                self.assertNotIn('/profile/', doc.links)

    def test_error_and_help_ids_are_unique_and_associated_with_fields(self):
        self.client.force_login(self.sender)
        responses = [self.client.post('/skills/add/', {'title':'', 'description':'short'}),
                     self.client.post('/barters/%s/chat/' % self.accepted.pk, {'content':'   '}),
                     self.client.post('/barters/%s/sessions/' % self.accepted.pk, {}),
                     self.client.get('/profile/edit/')]
        for response in responses:
            with self.subTest(template=response.templates[0].name):
                doc = self.document(response)
                self.assertEqual(len(doc.ids), len(set(doc.ids)))
                for field in doc.controls:
                    if field.get('id'):
                        self.assertIn(field['id'], doc.labels)
                    for target in field.get('aria-describedby', '').split():
                        self.assertIn(target, doc.ids)
        self.assertContains(responses[0], 'role="alert"')
        self.assertContains(responses[0], 'aria-invalid="true"')

    def test_authentication_error_summary_preserves_next_and_validation(self):
        response = self.client.post('/login/?next=/dashboard/', {'username':'missing', 'password':'invalid'})
        self.assertContains(response, 'name="next" value="/dashboard/"')
        self.assertContains(response, 'form-error-summary')
        self.assertTemplateUsed(response, 'ui/form_fields.html')
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)

    def test_member_links_resolve_and_visible_destinations_remain_accessible(self):
        settled = self.settled()
        self.client.force_login(self.sender)
        pages = ['/dashboard/', '/profile/', '/profile/edit/', '/skills/', '/skills/my/',
                 '/skills/add/', f'/skills/{self.requested.pk}/', '/barters/',
                 f'/barters/{self.accepted.pk}/chat/', f'/barters/{self.accepted.pk}/sessions/',
                 '/wallet/', '/notifications/', f'/reviews/sessions/{settled.pk}/',
                 f'/profiles/{self.recipient.pk}/']
        destinations = set()
        for path in pages:
            doc = self.document(self.client.get(path))
            for link in doc.links:
                target = urlsplit(link)
                if not target.scheme and target.path:
                    resolve(target.path)
                    destinations.add(target.path + ('?' + target.query if target.query else ''))
                elif not target.path and target.fragment:
                    self.assertIn(target.fragment, doc.ids)
        for target in sorted(destinations):
            with self.subTest(target=target):
                self.assertIn(self.client.get(target).status_code, [200, 302])

    def test_hidden_historical_references_are_text_without_unauthorized_links(self):
        SkillListing.objects.filter(pk=self.requested.pk).update(is_hidden=True)
        self.client.force_login(self.sender)
        for path in ['/barters/', f'/barters/{self.accepted.pk}/chat/', f'/barters/{self.accepted.pk}/sessions/']:
            doc = self.document(self.client.get(path))
            self.assertNotIn(self.requested.get_absolute_url(), doc.links)
            self.assertContains(self.client.get(path), self.requested.title)
        self.client.force_login(self.recipient)
        self.assertIn(self.requested.get_absolute_url(), self.document(self.client.get('/barters/')).links)

    def test_inactive_public_profiles_are_not_linked_from_skills_or_reviews(self):
        review = self.submit(self.settled())
        self.sender.is_active = False
        self.sender.save(update_fields=['is_active'])
        doc = self.document(self.client.get('/skills/'))
        self.assertNotIn(reverse('reviews:profile', args=[self.sender.pk]), doc.links)
        doc = self.document(self.client.get(reverse('reviews:profile', args=[review.recipient_id])))
        self.assertNotIn(reverse('reviews:profile', args=[self.sender.pk]), doc.links)

    def test_wallet_table_is_labeled_focusable_and_only_shows_own_ledger(self):
        self.client.force_login(self.sender)
        response = self.client.get('/wallet/')
        self.assertContains(response, 'role="region"')
        self.assertContains(response, 'tabindex="0"')
        self.assertContains(response, 'Your time-credit transaction history')
        self.assertEqual(response.context['wallet'].user_id, self.sender.pk)
        self.assertTrue(all(entry.wallet_id == self.sender.wallet.pk for entry in response.context['page_obj']))

    def test_journey_retains_chat_sessions_completion_wallet_and_review_actions(self):
        session = self.settled()
        self.client.force_login(self.sender)
        response = self.client.get(f'/barters/{self.accepted.pk}/sessions/')
        doc = self.document(response)
        self.assertIn(reverse('barters:chat', args=[self.accepted.pk]), doc.links)
        self.assertIn(reverse('credits:wallet') + '#transaction-history', doc.links)
        self.assertIn(reverse('reviews:create', args=[session.pk]), doc.links)
        self.assertContains(response, 'Completion progress: 2 of 2 confirmed.')
        self.assertContains(response, 'Credit transfer: complete.')

    def test_chat_bubbles_remain_escaped_and_participant_only(self):
        send_barter_message(request_id=self.accepted.pk, sender=self.sender, content='<script>private</script>')
        self.client.force_login(self.sender)
        response = self.client.get(f'/barters/{self.accepted.pk}/chat/')
        self.assertContains(response, '<span class="bc-sender">You</span>', html=True)
        self.assertContains(response, '&lt;script&gt;private&lt;/script&gt;')
        self.assertNotContains(response, '<script>private</script>')
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(f'/barters/{self.accepted.pk}/chat/').status_code, 404)

    @override_settings(DEBUG=False)
    def test_forbidden_and_missing_pages_offer_safe_real_recovery_links(self):
        self.client.force_login(self.sender)
        denied = self.client.get('/management/')
        self.assertEqual(denied.status_code, 403)
        self.assertTemplateUsed(denied, '403.html')
        missing = self.client.get('/no-such-screen/')
        self.assertEqual(missing.status_code, 404)
        self.assertTemplateUsed(missing, '404.html')
        self.assertContains(missing, '/skills/', status_code=404)
