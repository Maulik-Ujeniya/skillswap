"""Skill-management presentation contracts; backend CRUD remains unchanged."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse, resolve
from django.utils.html import escape

from core.test_shared_ui import InterfaceDocument
from skills.forms import SkillListingForm
from skills.models import SkillListing
from skills.tests import listing_data


class SkillManagementPresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='studio_owner')
        cls.other = get_user_model().objects.create_user(username='studio_other')
        cls.first = SkillListing.objects.create(owner=cls.owner, **listing_data(title='A useful skill to share'))
        cls.hidden = SkillListing.objects.create(owner=cls.owner, **listing_data(title='An owned moderated skill', is_hidden=True))
        cls.foreign = SkillListing.objects.create(owner=cls.other, **listing_data(title='Unrelated private workspace title'))

    def setUp(self):
        self.client.force_login(self.owner)

    def test_collection_summary_and_management_actions_are_owned_and_real(self):
        response = self.client.get(reverse('skills:my_skills'), {'owner':self.other.pk})
        self.assertContains(response, 'You have 2 skills in your collection.')
        self.assertContains(response, self.first.title)
        self.assertContains(response, self.hidden.title)
        self.assertNotContains(response, self.foreign.title)
        self.assertContains(response, 'Hidden by moderation')
        self.assertContains(response, 'Editing does not restore public visibility.')
        self.assertContains(response, 'Latest addition', count=1)
        doc = InterfaceDocument(response)
        hrefs = [a.get('href') for a in doc.links]
        for skill in [self.first, self.hidden]:
            for route in ['skills:detail','skills:edit','skills:delete']:
                self.assertIn(reverse(route, args=[skill.pk]), hrefs)
        self.assertNotIn(reverse('skills:edit', args=[self.foreign.pk]), hrefs)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))

    def test_empty_collection_has_honest_count_and_working_first_skill_action(self):
        empty = get_user_model().objects.create_user(username='empty_studio')
        self.client.force_login(empty)
        response = self.client.get('/skills/my/')
        self.assertContains(response, 'You have 0 skills in your collection.')
        self.assertContains(response, 'Add your first skill')
        self.assertContains(response, 'Your knowledge')
        self.assertNotContains(response, self.first.title)
        self.client.logout()
        self.assertRedirects(self.client.get('/skills/my/'), '/login/?next=/skills/my/', fetch_redirect_response=False)

    def test_add_and_edit_forms_keep_all_fields_labels_choices_and_post_csrf(self):
        for path,label,cancel in [('/skills/add/','Add Skill','/skills/my/'),
            (reverse('skills:edit',args=[self.first.pk]),'Edit Skill',self.first.get_absolute_url())]:
            response=self.client.get(path)
            doc=InterfaceDocument(response)
            form=[f for f in doc.forms if f.get('aria-label')==label][0]
            self.assertEqual(form['method'],'post')
            self.assertContains(response,'name="csrfmiddlewaretoken"')
            self.assertContains(response,'<fieldset',count=3)
            self.assertEqual({c['name'] for c in doc.controls},set(SkillListingForm.Meta.fields))
            for control in doc.controls:
                self.assertIn(control['id'],doc.labels)
                self.assertTrue(response.context['form'].fields[control['name']].required)
            self.assertEqual(len(doc.ids),len(set(doc.ids)))
            self.assertIn(cancel,[a.get('href') for a in doc.links])
            for field in ['category','proficiency_level','availability_status']:
                self.assertEqual(list(response.context['form'].fields[field].choices),list(SkillListingForm().fields[field].choices))

        # A select without an empty first choice need not render HTML required.
        for case, value, expected_code in [('omitted', None, 'required'),
                ('blank', '', 'required'), ('invalid', 'not-a-choice', 'invalid_choice')]:
            with self.subTest(availability=case):
                data = listing_data()
                if case == 'omitted':
                    data.pop('availability_status')
                else:
                    data['availability_status'] = value
                bound_form = SkillListingForm(data=data)
                self.assertFalse(bound_form.is_valid())
                self.assertEqual(
                    [error.code for error in bound_form.errors.as_data()['availability_status']],
                    [expected_code],
                )

    def test_invalid_submissions_retain_values_and_associated_errors_without_saving(self):
        before=list(SkillListing.objects.order_by('pk').values())
        data=listing_data(title='Keep this title after validation',description='short',category='design',proficiency_level='expert',availability_status='limited')
        for path in ['/skills/add/',reverse('skills:edit',args=[self.first.pk])]:
            response=self.client.post(path,data)
            self.assertEqual(response.status_code,200)
            self.assertContains(response,'role="alert"')
            self.assertContains(response,'aria-invalid="true"')
            self.assertContains(response,'href="#id_description"')
            self.assertContains(response,'value="Keep this title after validation"')
            for value in ['design','expert','limited']:
                self.assertContains(response,f'value="{value}" selected')
            doc=InterfaceDocument(response)
            self.assertEqual(len(doc.ids),len(set(doc.ids)))
            for control in doc.controls:
                for target in control.get('aria-describedby','').split():
                    self.assertIn(target,doc.ids)
        self.assertEqual(list(SkillListing.objects.order_by('pk').values()),before)

    def test_editor_cancel_targets_and_hidden_status_do_not_imply_restore(self):
        response=self.client.get(reverse('skills:edit',args=[self.hidden.pk]))
        self.assertContains(response,'Save changes')
        self.assertContains(response,'Editing this skill does not restore its public visibility.')
        self.assertContains(response,escape(self.hidden.title))
        self.assertContains(response,f'href="{self.hidden.get_absolute_url()}"')
        protected=Client(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post('/skills/add/',listing_data()).status_code,403)

    def test_new_layer_is_scoped_and_shared_home_card_remains_unchanged(self):
        for path in ['/skills/my/','/skills/add/',reverse('skills:edit',args=[self.first.pk])]:
            self.assertContains(self.client.get(path),'/static/css/skill-management.css')
        for path in ['/','/dashboard/','/skills/',self.first.get_absolute_url(),'/wallet/','/barters/','/profile/edit/','/notifications/']:
            self.assertNotContains(self.client.get(path),'/static/css/skill-management.css')
        home=self.client.get('/')
        self.assertTemplateUsed(home,'skills/_listing_card.html')
        self.assertNotContains(home,'sm-owned-card')
        self.assertContains(home,'listing-card')

    def test_management_navigation_routes_resolve_and_delete_is_confirmation_get(self):
        response=self.client.get('/skills/my/')
        for link in InterfaceDocument(response).links:
            href=link.get('href','')
            if href.startswith('/'):
                resolve(href.split('?')[0].split('#')[0])
        response=self.client.get(reverse('skills:delete',args=[self.first.pk]))
        self.assertContains(response,'This cannot be undone.')
        self.assertTrue(SkillListing.objects.filter(pk=self.first.pk).exists())
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse('skills:edit',args=[self.first.pk])).status_code,404)
        self.assertEqual(self.client.get(reverse('skills:delete',args=[self.first.pk])).status_code,404)

    def test_owned_skill_content_and_bound_title_are_html_escaped(self):
        self.first.title='<script>unsafe studio title</script>'
        self.first.description='<img src=x onerror=alert(1)> This is only untrusted text.'
        self.first.save(update_fields=['title','description'])
        for path in ['/skills/my/',reverse('skills:edit',args=[self.first.pk])]:
            response=self.client.get(path)
            self.assertContains(response,'&lt;script&gt;unsafe studio title&lt;/script&gt;')
            self.assertNotContains(response,'<script>unsafe studio title</script>')
            self.assertNotContains(response,'<img src=x')
