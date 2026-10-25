from importlib import import_module
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import UserProfile
from .profile_forms import ProfileForm


User = get_user_model()


def picture_file(name="portrait.png", size=(48, 48), format="PNG", tail=b""):
    output = BytesIO()
    Image.new("RGB", size, color="green").save(output, format=format)
    return SimpleUploadedFile(name, output.getvalue() + tail, content_type="image/" + format.lower())


class ProfileCreationTests(TestCase):
    def test_user_creation_automatically_creates_one_blank_profile(self):
        user = User.objects.create_user(username="profilemember")
        self.assertEqual(UserProfile.objects.filter(user=user).count(), 1)
        self.assertEqual(user.profile.bio, "")
        self.assertEqual(user.profile.location, "")
        self.assertEqual(user.profile.skills, "")
        self.assertEqual(user.profile.interests, "")
        self.assertFalse(user.profile.profile_picture)

    def test_registration_creates_profile_without_changing_authentication(self):
        password = "Copper-River!729-Quartz"
        response = self.client.post(reverse("accounts:register"), {
            "username": "registered", "email": "registered@example.com",
            "password1": password, "password2": password,
        })
        self.assertRedirects(response, reverse("accounts:verify_email"))
        user = User.objects.get(username="registered")
        self.assertTrue(UserProfile.objects.filter(user=user).exists())
        self.assertTrue(user.check_password(password))

    def test_saving_user_preserves_existing_profile(self):
        user = User.objects.create_user(username="existing")
        profile = user.profile
        profile.bio = "Keep my existing bio."
        profile.save()
        user.email = "changed@example.com"
        user.save()
        profile.refresh_from_db()
        self.assertEqual(profile.bio, "Keep my existing bio.")
        self.assertEqual(UserProfile.objects.filter(user=user).count(), 1)

    def test_one_to_one_constraint(self):
        user = User.objects.create_user(username="singleprofile")
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.create(user=user)


class ProfilePageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(username="owner", email="owner@example.com")
        cls.other = User.objects.create_user(username="other", email="other@example.com")
        cls.other.profile.bio = "Other member's private profile text."
        cls.other.profile.save()

    def setUp(self):
        self.client.force_login(self.owner)

    def test_profile_and_edit_require_authentication(self):
        guest = Client()
        for route in ["accounts:profile", "accounts:profile_edit"]:
            with self.subTest(route=route):
                url = reverse(route)
                response = guest.get(url)
                self.assertRedirects(response, reverse("accounts:login") + "?next=" + url)
        response = guest.post(reverse("accounts:profile_edit"), {"bio": "Not allowed"})
        self.assertEqual(response.status_code, 302)
        self.owner.profile.refresh_from_db()
        self.assertEqual(self.owner.profile.bio, "")

    def test_view_renders_only_own_profile_with_fallback_avatar(self):
        response = self.client.get(reverse("accounts:profile"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "accounts/profile_detail.html")
        self.assertContains(response, "owner")
        self.assertContains(response, "profile-avatar-placeholder")
        self.assertNotContains(response, self.other.profile.bio)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_edit_page_has_csrf_and_upload_encoding(self):
        response = self.client.get(reverse("accounts:profile_edit"))
        self.assertTemplateUsed(response, "accounts/profile_edit.html")
        self.assertContains(response, 'enctype="multipart/form-data"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_successful_edit_persists_all_text_fields(self):
        values = {"bio": "I enjoy teaching.\nLet’s learn together.", "location": "Ahmedabad", "skills": "Python, cooking", "interests": "Guitar, gardening"}
        response = self.client.post(reverse("accounts:profile_edit"), values, follow=True)
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertContains(response, "Your profile has been updated.")
        profile = UserProfile.objects.get(user=self.owner)
        for name, value in values.items():
            self.assertEqual(getattr(profile, name), value)
        self.assertContains(response, "Ahmedabad")
        self.assertContains(response, "Python, cooking")

    def test_posted_owner_ids_cannot_edit_another_profile_or_privileges(self):
        response = self.client.post(reverse("accounts:profile_edit"), {
            "bio": "My own update", "user": self.other.pk, "user_id": self.other.pk,
            "id": self.other.profile.pk, "is_staff": "true", "username": "takeover",
        })
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(UserProfile.objects.get(user=self.owner).bio, "My own update")
        self.assertEqual(UserProfile.objects.get(user=self.other).bio, "Other member's private profile text.")
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.username, "owner")
        self.assertFalse(self.owner.is_staff)
        self.assertFalse(UserProfile.objects.filter(user_id=self.other.pk).exclude(pk=self.other.profile.pk).exists())

    def test_query_parameter_cannot_select_another_profile(self):
        response = self.client.get(reverse("accounts:profile"), {"user_id": self.other.pk})
        self.assertEqual(response.context["profile"].user_id, self.owner.pk)
        self.assertEqual(self.client.post(f"/profile/{self.other.pk}/edit/", {"bio": "Not allowed"}).status_code, 404)

    def test_csrf_is_required_and_valid_submission_works(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        self.assertEqual(client.post(reverse("accounts:profile_edit"), {"bio": "Blocked"}).status_code, 403)
        client.get(reverse("accounts:profile_edit"))
        response = client.post(reverse("accounts:profile_edit"), {
            "bio": "CSRF checked", "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertRedirects(response, reverse("accounts:profile"))
        self.assertEqual(UserProfile.objects.get(user=self.owner).bio, "CSRF checked")

    def test_field_lengths_rejected_without_saving(self):
        response = self.client.post(reverse("accounts:profile_edit"), {
            "bio": "x" * 1001, "location": "x" * 101, "skills": "x" * 1001, "interests": "x" * 1001,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context["form"].errors), {"bio", "location", "skills", "interests"})
        self.assertEqual(UserProfile.objects.get(user=self.owner).bio, "")

    def test_empty_profile_can_be_saved(self):
        self.assertRedirects(self.client.post(reverse("accounts:profile_edit"), {}), reverse("accounts:profile"))

    def test_profile_text_is_escaped(self):
        self.client.post(reverse("accounts:profile_edit"), {"bio": "<script>alert('x')</script>"})
        response = self.client.get(reverse("accounts:profile"))
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>alert(")

    def test_missing_legacy_profile_is_recovered_on_view_and_edit(self):
        for route in ["accounts:profile", "accounts:profile_edit"]:
            UserProfile.objects.filter(user=self.owner).delete()
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(UserProfile.objects.filter(user=self.owner).count(), 1)

    def test_dashboard_and_navbar_link_to_profiles(self):
        response = self.client.get(reverse("accounts:dashboard"))
        self.assertContains(response, 'href="/profile/"')
        self.assertContains(response, 'href="/profile/edit/"')


class ProfilePictureTests(TestCase):
    def setUp(self):
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.media.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.user = User.objects.create_user(username="photomember")
        self.client.force_login(self.user)

    def test_picture_is_optional(self):
        form = ProfileForm(data={"bio": "No photo"}, instance=self.user.profile)
        self.assertTrue(form.is_valid(), form.errors)
        profile = form.save()
        self.assertFalse(profile.profile_picture)

    def test_valid_picture_is_uploaded_and_displayed(self):
        response = self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file("personal-name.png")}, follow=True)
        self.assertRedirects(response, reverse("accounts:profile"))
        self.user.profile.refresh_from_db()
        picture = self.user.profile.profile_picture
        self.assertTrue(Path(picture.path).is_file())
        self.assertTrue(picture.name.startswith("profile_pictures/"))
        self.assertNotIn("personal-name", picture.name)
        self.assertContains(response, picture.url)

    def test_upload_is_reencoded_and_resized(self):
        marker = b"not-image-data-to-remove"
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file(size=(1600, 800), tail=marker)})
        picture = UserProfile.objects.get(user=self.user).profile_picture
        self.assertNotIn(marker, Path(picture.path).read_bytes())
        with Image.open(picture.path) as image:
            self.assertEqual(image.size, (1024, 512))

    def test_jpeg_and_webp_are_accepted(self):
        for format in ["JPEG", "WEBP"]:
            with self.subTest(format=format):
                form = ProfileForm(data={}, files={"profile_picture": picture_file("portrait." + format.lower(), format=format)}, instance=UserProfile.objects.get(user=self.user))
                self.assertTrue(form.is_valid(), form.errors)

    def test_nonimage_and_unsupported_image_are_rejected(self):
        files = [SimpleUploadedFile("fake.png", b"<script>bad</script>", content_type="image/png"), picture_file("animation.gif", format="GIF")]
        for picture in files:
            with self.subTest(filename=picture.name):
                response = self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture})
                self.assertIn("profile_picture", response.context["form"].errors)
        self.assertFalse(UserProfile.objects.get(user=self.user).profile_picture)
        self.assertEqual(list(Path(self.media.name).rglob("*")), [])

    def test_oversized_file_is_rejected(self):
        picture = picture_file(tail=b"x" * (2 * 1024 * 1024))
        response = self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture})
        self.assertFormError(response.context["form"], "profile_picture", "Choose a picture no larger than 2 MB.")

    def test_oversized_dimensions_are_rejected(self):
        response = self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file(size=(4097, 2))})
        self.assertFormError(response.context["form"], "profile_picture", "Picture dimensions must not exceed 4,096 × 4,096 pixels.")

    def test_edit_without_picture_preserves_it_and_clear_removes_reference(self):
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        original = UserProfile.objects.get(user=self.user).profile_picture.name
        self.client.post(reverse("accounts:profile_edit"), {"bio": "Updated text"})
        self.assertEqual(UserProfile.objects.get(user=self.user).profile_picture.name, original)
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture-clear": "on"})
        self.assertFalse(UserProfile.objects.get(user=self.user).profile_picture)

    def test_invalid_edit_does_not_replace_existing_picture(self):
        self.client.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        original = UserProfile.objects.get(user=self.user).profile_picture.name
        response = self.client.post(reverse("accounts:profile_edit"), {"bio": "x" * 1001, "profile_picture": picture_file()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(UserProfile.objects.get(user=self.user).profile_picture.name, original)
        self.assertEqual(len(list(Path(self.media.name).rglob("*.png"))), 1)


class ProfileBackfillMigrationTests(TransactionTestCase):
    def test_backfill_preserves_users_and_existing_profile_data_and_is_idempotent(self):
        executor = MigrationExecutor(connection)
        executor.migrate([("accounts", "0001_initial")])
        try:
            old_apps = executor.loader.project_state([("accounts", "0001_initial")]).apps
            OldUser = old_apps.get_model("auth", "User")
            OldProfile = old_apps.get_model("accounts", "UserProfile")
            legacy = OldUser.objects.create(username="legacy", email="legacy@example.com", password="existing-hash")
            populated = OldUser.objects.create(username="populated", password="another-existing-hash")
            OldProfile.objects.create(user_id=populated.pk, bio="Keep this bio", location="Surat")
            executor = MigrationExecutor(connection)
            executor.migrate([("accounts", "0002_backfill_user_profiles")])
            self.assertTrue(UserProfile.objects.filter(user_id=legacy.pk).exists())
            self.assertEqual(UserProfile.objects.get(user_id=populated.pk).bio, "Keep this bio")
            self.assertEqual(UserProfile.objects.get(user_id=populated.pk).location, "Surat")
            self.assertEqual(User.objects.get(pk=legacy.pk).password, "existing-hash")
            self.assertEqual(User.objects.get(pk=legacy.pk).email, "legacy@example.com")
            migration = import_module("accounts.migrations.0002_backfill_user_profiles")
            with connection.schema_editor() as editor:
                migration.create_existing_profiles(apps, editor)
            self.assertEqual(UserProfile.objects.count(), 2)
        finally:
            MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
