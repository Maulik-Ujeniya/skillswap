"""Private page/display and non-destructive lifecycle regressions in disposable storage."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf.urls.static import static
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import UserProfile
from .test_profiles import picture_file


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class MediaPrivacyTests(TestCase):
    def setUp(self):
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        context = override_settings(MEDIA_ROOT=self.media.name)
        context.enable()
        self.addCleanup(context.disable)
        self.owner = get_user_model().objects.create_user("privacy_fixture")
        self.other = get_user_model().objects.create_user("other_fixture")
        self.client.force_login(self.owner)
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        self.picture = UserProfile.objects.get(user=self.owner).profile_picture

    def test_edit_link_uses_neutral_label_and_keeps_working_url_and_clear_control(self):
        response = self.client.get(reverse("accounts:profile_edit"))
        self.assertContains(response, "Current profile image")
        self.assertContains(response, f'href="{self.picture.url}"')
        self.assertContains(response, 'name="profile_picture-clear"')
        self.assertNotContains(response, f'>{self.picture.name}</a>')

    def test_widget_uses_one_lookup_even_when_storage_availability_changes(self):
        from .profile_forms import ProfilePictureInput
        url = "https://media.example.invalid/fixture.png"
        for sequence in ([None, url], [url, None]):
            with self.subTest(sequence=sequence), patch("accounts.profile_forms.stored_picture_url", side_effect=sequence) as lookup:
                html = ProfilePictureInput().render("profile_picture", self.picture)
            lookup.assert_called_once_with(self.picture)
            self.assertNotIn('href=""', html)
            if sequence[0]:
                self.assertIn(f'href="{url}"', html)
                self.assertIn('name="profile_picture-clear"', html)
            else:
                self.assertNotIn('href=', html)

    def test_storage_url_error_does_not_break_either_profile_page_or_leak_details(self):
        for error in (OSError("synthetic-private-path-and-credentials"), NotImplementedError("synthetic-private-path-and-credentials")):
            with self.subTest(error=type(error).__name__), patch.object(self.picture.storage, "url", side_effect=error):
                for route in ("accounts:profile", "accounts:profile_edit"):
                    response = self.client.get(reverse(route))
                    self.assertEqual(response.status_code, 200)
                    self.assertNotContains(response, "synthetic-private-path-and-credentials")
                    self.assertIsNone(response.context["profile_picture_url"])
        self.assertEqual(UserProfile.objects.get(user=self.owner).profile_picture.name, self.picture.name)

    def test_invalid_stored_path_is_not_used_to_access_unrelated_files(self):
        sentinel = Path(self.media.name) / "unrelated.txt"
        sentinel.write_text("keep")
        UserProfile.objects.filter(user=self.owner).update(profile_picture="../unrelated.txt")
        for route in ("accounts:profile", "accounts:profile_edit"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, "../unrelated.txt")
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(UserProfile.objects.get(user=self.owner).profile_picture.name, "../unrelated.txt")

    def test_replace_clear_and_invalid_upload_leave_original_and_unrelated_files_intact(self):
        sentinel = Path(self.media.name) / "unrelated.txt"
        sentinel.write_text("keep")
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        replacement = UserProfile.objects.get(user=self.owner).profile_picture
        from django.core.files.uploadedfile import SimpleUploadedFile
        response = self.client.post(reverse("accounts:profile_edit"), {
            "profile_picture": SimpleUploadedFile("bad.png", b"not an image")})
        self.assertIn("profile_picture", response.context["form"].errors)
        self.assertEqual(UserProfile.objects.get(user=self.owner).profile_picture.name, replacement.name)
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture-clear": "on"})
        self.assertFalse(UserProfile.objects.get(user=self.owner).profile_picture)
        self.assertTrue(self.picture.storage.exists(self.picture.name))
        self.assertTrue(replacement.storage.exists(replacement.name))
        self.assertEqual(sentinel.read_text(), "keep")

    def test_failure_keeps_original_reference_and_no_unauthorized_changes(self):
        with patch.object(self.picture.storage, "save", side_effect=OSError("synthetic-private-diagnostic")):
            response = self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "synthetic-private-diagnostic")
        self.client.force_login(self.other)
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file(), "user_id": self.owner.pk})
        self.assertEqual(UserProfile.objects.get(user=self.owner).profile_picture.name, self.picture.name)
        self.assertTrue(self.picture.storage.exists(self.picture.name))

    def test_missing_file_edit_control_has_no_broken_initial_link(self):
        UserProfile.objects.filter(user=self.owner).update(profile_picture="profile_pictures/missing.png")
        response = self.client.get(reverse("accounts:profile_edit"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'href="/media/profile_pictures/missing.png"')
        self.assertIsNone(response.context["profile_picture_url"])

    @override_settings(DEBUG=True)
    def test_existing_development_media_access_is_unchanged_without_exposing_photo_on_public_profile(self):
        urls = tuple(static("/media/", document_root=self.media.name))
        with override_settings(ROOT_URLCONF=urls):
            response = Client().get(self.picture.url)
            self.assertEqual(response.status_code, 200)
            # Fully consuming a Django test-client stream closes it through its
            # wrapper. A second close emits request_finished outside that wrapper
            # and can close TestCase's transaction connection.
            self.assertTrue(b"".join(response.streaming_content).startswith(b"\x89PNG"))
            self.assertTrue(response.closed)
        public = Client().get(reverse("reviews:profile", args=[self.owner.pk]))
        self.assertEqual(public.status_code, 200)
        self.assertNotContains(public, self.picture.url)
