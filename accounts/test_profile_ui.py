"""Presentation regression coverage; existing profile privacy and uploads stay intact."""
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import resolve, reverse

from accounts.models import UserProfile
from accounts.profile_forms import ProfileForm
from accounts.test_profiles import picture_file
from core.test_shared_ui import InterfaceDocument
from reviews.tests import ReviewFixtures


class ProfilePresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user(username='profile_studio')
        cls.other = get_user_model().objects.create_user(username='other_profile_studio')
        cls.other.profile.bio = 'Other account private biography'
        cls.other.profile.save()

    def setUp(self):
        self.client.force_login(self.owner)

    def test_private_overview_uses_only_own_details_and_working_actions(self):
        profile = self.owner.profile
        profile.bio, profile.location = 'My own story', 'Surat'
        profile.skills, profile.interests = 'Watercolour', 'Learning guitar'
        profile.save()
        response = self.client.get(reverse('accounts:profile'), {'user_id': self.other.pk})
        for value in ['My own story', 'Surat', 'Watercolour', 'Learning guitar']:
            self.assertContains(response, value)
        self.assertNotContains(response, self.other.profile.bio)
        doc = InterfaceDocument(response)
        hrefs = [link.get('href') for link in doc.links]
        for name in ['accounts:profile_edit', 'accounts:dashboard', 'skills:my_skills', 'skills:list']:
            self.assertIn(reverse(name), hrefs)
        self.assertIn(reverse('reviews:profile', args=[self.owner.pk]), hrefs)
        for href in hrefs:
            if href and href.startswith('/'):
                resolve(href.split('?')[0].split('#')[0])
        self.assertEqual(len(doc.ids), len(set(doc.ids)))

    def test_empty_details_have_honest_fallbacks(self):
        response = self.client.get(reverse('accounts:profile'))
        for text in ['profile-avatar-placeholder', 'Tell us a little about yourself.',
                     'Add your city or location.', 'Add the skills you can share or teach.',
                     'What would you love to learn?']:
            self.assertContains(response, text)

    def test_editor_retains_real_fields_optional_validation_and_upload_encoding(self):
        response = self.client.get(reverse('accounts:profile_edit'))
        doc = InterfaceDocument(response)
        form = [f for f in doc.forms if f.get('aria-label') == 'Edit your profile'][0]
        self.assertEqual(form['method'], 'post')
        self.assertEqual(form['enctype'], 'multipart/form-data')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, '<fieldset', count=3)
        self.assertEqual({c['name'] for c in doc.controls}, set(ProfileForm.Meta.fields))
        for control in doc.controls:
            self.assertIn(control['id'], doc.labels)
        self.assertTrue(all(not f.required for f in response.context['form'].fields.values()))
        self.assertContains(response, 'Save Changes')
        self.assertContains(response, 'href="/profile/"')
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post('/profile/edit/', {'bio': 'Blocked'}).status_code, 403)

    def test_invalid_submission_keeps_values_and_errors_without_saving(self):
        response = self.client.post('/profile/edit/', {'bio': 'x' * 1001, 'location': 'Keep this city'})
        self.assertContains(response, 'role="alert"')
        self.assertContains(response, 'href="#id_bio"')
        self.assertContains(response, 'value="Keep this city"')
        self.assertContains(response, 'aria-invalid="true"')
        self.assertEqual(UserProfile.objects.get(user=self.owner).location, '')

    def test_uploaded_picture_preview_replace_clear_and_invalid_file(self):
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            self.assertRedirects(self.client.post('/profile/edit/', {'profile_picture': picture_file()}), '/profile/')
            profile = UserProfile.objects.get(user=self.owner)
            self.assertTrue(Path(profile.profile_picture.path).is_file())
            self.assertContains(self.client.get('/profile/'), profile.profile_picture.url)
            response = self.client.get('/profile/edit/')
            self.assertContains(response, 'Your current profile picture')
            self.assertContains(response, 'name="profile_picture-clear"')
            self.client.post('/profile/edit/', {'profile_picture': picture_file('replacement.png')})
            replaced = UserProfile.objects.get(user=self.owner).profile_picture.name
            self.assertNotEqual(replaced, profile.profile_picture.name)
            self.client.post('/profile/edit/', {'profile_picture-clear': 'on'})
            self.assertFalse(UserProfile.objects.get(user=self.owner).profile_picture)
            response = self.client.post('/profile/edit/', {'profile_picture': picture_file('unsupported.gif', format='GIF')})
            self.assertIn('profile_picture', response.context['form'].errors)
            self.assertContains(response, 'href="#id_profile_picture"')

    def test_assets_are_scoped_and_private_pages_remain_protected(self):
        for url in ['/profile/', '/profile/edit/']:
            self.assertContains(self.client.get(url), '/static/css/profiles.css')
        for url in ['/', '/dashboard/', '/skills/', '/skills/my/', '/wallet/', '/notifications/']:
            self.assertNotContains(self.client.get(url), '/static/css/profiles.css')
        self.client.logout()
        for url in ['/profile/', '/profile/edit/']:
            self.assertRedirects(self.client.get(url), '/login/?next=' + url, fetch_redirect_response=False)


class PublicProfilePresentationTests(ReviewFixtures, TestCase):
    def test_public_profile_preserves_summary_and_never_exposes_private_fields(self):
        profile = self.recipient.profile
        profile.bio, profile.location = 'Private story marker', 'Private city marker'
        profile.skills, profile.interests = 'Private skill marker', 'Private interest marker'
        profile.profile_picture = 'profile_pictures/private-marker.png'
        profile.save()
        self.submit(self.settled(), rating=4, text='A thoughtful and helpful exchange.')
        response = self.client.get(reverse('reviews:profile', args=[self.recipient.pk]))
        for text in ['4.0 / 5 stars', '1 review', 'A thoughtful and helpful exchange.', '/static/css/profiles.css']:
            self.assertContains(response, text)
        for text in [profile.bio, profile.location, profile.skills, profile.interests,
                     profile.profile_picture.name, self.recipient.email]:
            if text:
                self.assertNotContains(response, text)
        self.assertNotContains(response, 'Your private profile')
        self.client.force_login(self.recipient)
        self.assertContains(self.client.get(reverse('reviews:profile', args=[self.recipient.pk])), 'Your private profile')

    def test_public_empty_state_is_honest_and_post_is_rejected(self):
        url = reverse('reviews:profile', args=[self.stranger.pk])
        response = self.client.get(url)
        self.assertContains(response, 'No ratings yet.')
        self.assertContains(response, 'No reviews yet.')
        self.assertNotContains(response, '0.0 / 5')
        self.assertEqual(self.client.post(url, {'rating': 5}).status_code, 405)

    def test_review_text_is_escaped_hidden_reviews_omitted_and_links_valid(self):
        visible = self.submit(self.settled(), text='<script>review marker</script>')
        hidden = self.submit(self.settled(), text='Hidden review marker')
        type(hidden).objects.filter(pk=hidden.pk).update(is_hidden=True)
        response = self.client.get(reverse('reviews:profile', args=[self.recipient.pk]))
        self.assertContains(response, '&lt;script&gt;review marker&lt;/script&gt;')
        self.assertNotContains(response, '<script>review marker</script>')
        self.assertNotContains(response, hidden.text)
        self.assertEqual(response.context['summary']['count'], 1)
        for link in InterfaceDocument(response).links:
            href = link.get('href', '')
            if href.startswith('/'):
                resolve(href.split('?')[0].split('#')[0])
