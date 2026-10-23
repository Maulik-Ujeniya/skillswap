"""Presentation regressions for the existing marketplace and detail workflows."""
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.urls import reverse, resolve
from django.utils.html import escape

from core.test_shared_ui import InterfaceDocument
from skills.models import SkillListing
from skills.tests import listing_data


class MarketplacePresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='market_teacher', email='private-teacher@example.com')
        cls.learner = get_user_model().objects.create_user(username='market_learner')
        cls.skill = SkillListing.objects.create(owner=cls.owner, **listing_data(title='Creative Python', category='design', availability_status='limited'))
        cls.hidden = SkillListing.objects.create(owner=cls.owner, **listing_data(title='Private hidden lesson', is_hidden=True))
        cls.other = SkillListing.objects.create(owner=cls.learner, **listing_data(title='Other public lesson'))

    def test_public_cards_use_actual_records_and_existing_detail_routes(self):
        response = self.client.get('/skills/')
        self.assertContains(response, '2 skills found.')
        self.assertContains(response, self.skill.title)
        self.assertNotContains(response, self.hidden.title)
        self.assertNotContains(response, self.owner.email)
        self.assertTemplateUsed(response, 'skills/_marketplace_card.html')
        doc = InterfaceDocument(response)
        for skill in [self.skill, self.other]:
            self.assertIn(skill.get_absolute_url(), [link.get('href') for link in doc.links])
        self.assertContains(response, 'View Skill', count=2)
        for link in doc.links:
            href = link['href']
            if href.startswith('/'):
                resolve(href.split('?')[0].split('#')[0])
        self.assertEqual(len(doc.ids), len(set(doc.ids)))

    def test_combined_search_fields_keep_values_and_clear_restores_all_records(self):
        params = {'q':'Creative', 'category':'design', 'proficiency_level':'advanced', 'availability_status':'limited'}
        for actor in [None, self.learner]:
            if actor:
                self.client.force_login(actor)
            response = self.client.get('/skills/', params)
            self.assertEqual(list(response.context['listings']), [self.skill])
            self.assertContains(response, '1 skill found.')
            doc = InterfaceDocument(response)
            search = [form for form in doc.forms if form.get('role')=='search']
            self.assertEqual(search[0]['method'], 'get')
            self.assertEqual(search[0]['action'], '/skills/')
            self.assertContains(response, 'value="Creative"')
            for value in ['design', 'advanced', 'limited']:
                self.assertContains(response, f'value="{value}" selected')
            self.assertContains(response, 'Clear Filters')
            self.assertEqual(len(self.client.get('/skills/').context['listings']), 2)

    def test_empty_and_invalid_filters_keep_honest_help_and_labeled_controls(self):
        response = self.client.get('/skills/', {'q':'no-such-listed-skill'})
        self.assertContains(response, '0 skills found.')
        self.assertContains(response, 'No matching skills')
        response = self.client.get('/skills/', {'category':'not-a-category'})
        self.assertContains(response, 'Please correct your search or filters.')
        self.assertNotContains(response, '0 skills found.')
        self.assertFalse(response.context['listings'])
        doc = InterfaceDocument(response)
        for control in doc.controls:
            self.assertIn(control['id'], doc.labels)

    def test_guest_request_action_preserves_login_next_and_actual_details(self):
        response = self.client.get(self.skill.get_absolute_url())
        target = reverse('barters:create', args=[self.skill.pk])
        self.assertContains(response, f'href="/login/?next={target}"')
        self.assertContains(response, 'Log in to request this skill')
        for value in [self.skill.title, self.skill.description, self.skill.get_category_display(), self.skill.get_proficiency_level_display(), self.skill.get_availability_status_display(), self.owner.username]:
            self.assertContains(response, escape(value))
        self.assertNotContains(response, self.owner.email)
        self.assertNotContains(response, 'Delete Skill')
        self.assertNotContains(response, 'Edit Skill')

    def test_member_and_owner_actions_preserve_existing_permissions(self):
        self.client.force_login(self.learner)
        response = self.client.get(self.skill.get_absolute_url())
        self.assertContains(response, f'href="{reverse("barters:create", args=[self.skill.pk])}"')
        self.assertContains(response, 'Request this skill')
        self.assertNotContains(response, 'Edit Skill')
        self.assertEqual(self.client.get(reverse('skills:edit', args=[self.skill.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('skills:delete', args=[self.skill.pk])).status_code, 404)
        self.client.force_login(self.owner)
        response = self.client.get(self.skill.get_absolute_url())
        self.assertContains(response, 'Edit Skill')
        self.assertContains(response, 'Delete Skill')
        self.assertNotContains(response, 'Request this skill')
        self.assertEqual(self.client.get(reverse('barters:create', args=[self.skill.pk])).status_code, 403)

    def test_hidden_listing_stays_private_and_owner_sees_moderation_guidance(self):
        self.assertEqual(self.client.get(self.hidden.get_absolute_url()).status_code, 404)
        self.client.force_login(self.learner)
        self.assertEqual(self.client.get(self.hidden.get_absolute_url()).status_code, 404)
        self.client.force_login(self.owner)
        response = self.client.get(self.hidden.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Editing does not restore public visibility.')
        self.assertNotContains(response, 'Request this skill')

    def test_availability_is_displayed_without_inventing_a_new_request_rule(self):
        self.skill.availability_status='unavailable'
        self.skill.save(update_fields=['availability_status'])
        self.client.force_login(self.learner)
        response = self.client.get(self.skill.get_absolute_url())
        self.assertContains(response, 'Currently unavailable')
        self.assertContains(response, f'href="{reverse("barters:create", args=[self.skill.pk])}"')

    def test_inactive_provider_has_no_broken_public_profile_link(self):
        self.owner.is_active=False
        self.owner.save(update_fields=['is_active'])
        for path in ['/skills/', self.skill.get_absolute_url()]:
            response = self.client.get(path)
            doc=InterfaceDocument(response)
            self.assertNotIn(reverse('reviews:profile', args=[self.owner.pk]), [link.get('href') for link in doc.links])

    def test_new_asset_is_scoped_and_old_my_skills_card_is_preserved(self):
        for path in ['/skills/', self.skill.get_absolute_url()]:
            self.assertContains(self.client.get(path), '/static/css/marketplace.css')
        self.client.force_login(self.owner)
        for path in ['/', '/dashboard/', '/skills/my/', '/skills/add/', '/profile/', '/wallet/', '/barters/', '/notifications/']:
            self.assertNotContains(self.client.get(path), '/static/css/marketplace.css')
        self.assertTemplateUsed(self.client.get('/skills/my/'), 'skills/_listing_card.html')

    def test_untrusted_text_is_escaped_and_read_requests_do_not_write_data(self):
        self.skill.title='<script>unsafe</script>'
        self.skill.description='<img src=x onerror=alert(1)> teach this real skill'
        self.skill.save(update_fields=['title','description'])
        with CaptureQueriesContext(connection) as queries:
            for path in ['/skills/', self.skill.get_absolute_url()]:
                response=self.client.get(path)
                self.assertContains(response, '&lt;script&gt;unsafe&lt;/script&gt;')
                self.assertNotContains(response, '<script>unsafe</script>')
                self.assertNotContains(response, '<img src=x')
        self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT','UPDATE','DELETE')) for q in queries))
