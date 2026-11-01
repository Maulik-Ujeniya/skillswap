"""Synthetic images and disposable storage only; no cloud or real media access."""
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import Storage, InMemoryStorage, StorageHandler
from django.db import models
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core import test_deployment
from skills.models import SkillListing
from .models import UserProfile
from .test_profiles import picture_file


class MemoryMediaStorage(Storage):
    """Test adapter whose public API deliberately has no filesystem path/delete."""
    def __init__(self):
        self.memory = InMemoryStorage()

    def _save(self, name, content):
        return self.memory.save(name, content)

    def _open(self, name, mode="rb"):
        return self.memory.open(name, mode)

    def exists(self, name):
        return self.memory.exists(name)

    def url(self, name):
        return self.memory.url(name)


class MediaConfigurationTests(SimpleTestCase):
    def load(self, **extra):
        return test_deployment.ProductionSettingsTests().load(**extra)

    def test_unconfigured_storage_keeps_local_defaults(self):
        for debug in ("true", "false"):
            values = self.load(DJANGO_DEBUG=debug)
            self.assertEqual(values["MEDIA_URL"], "/media/")
            self.assertEqual(values["MEDIA_ROOT"], values["BASE_DIR"] / "media")
            self.assertEqual(values["STORAGES"]["default"]["BACKEND"], "django.core.files.storage.FileSystemStorage")

    def test_selected_backend_uses_django_storage_api_without_local_paths(self):
        values = self.load(DJANGO_MEDIA_STORAGE_BACKEND="accounts.test_media_readiness.MemoryMediaStorage",
                           DJANGO_MEDIA_URL="https://uploads.example.invalid/")
        storage = StorageHandler(backends=values["STORAGES"])["default"]
        name = storage.save("profile_pictures/fixture.png", picture_file())
        self.assertTrue(storage.exists(name))
        with self.assertRaises(NotImplementedError):
            storage.path(name)
        self.assertIn("profile_pictures/fixture.png", storage.url(name))

    def test_unsafe_production_media_configuration_fails_clearly(self):
        for extra in ({"DJANGO_MEDIA_ROOT": "relative/path"},
                {"DJANGO_MEDIA_STORAGE_BACKEND": "not a class"},
                *({"DJANGO_MEDIA_URL": url} for url in ("/media/", "http://uploads.example.invalid/",
                    "https://user:secret@uploads.example.invalid/", "https://uploads.example.invalid/?secret=value",
                    "https://[bad", "https://uploads.example.invalid:bad/", "https://bad host.invalid/",
                    "https://*.example.invalid/", "https://production.example.invalid/media/"))):
            with self.subTest(extra=extra), self.assertRaises(ImproperlyConfigured):
                self.load(**extra)
        with TemporaryDirectory() as root:
            with self.assertRaises(ImproperlyConfigured):
                self.load(DJANGO_MEDIA_ROOT=str(self.load()["STATIC_ROOT"]))
            self.assertEqual(str(self.load(DJANGO_MEDIA_ROOT=root)["MEDIA_ROOT"]), root)

    def test_skill_images_are_not_an_existing_feature(self):
        self.assertFalse(any(isinstance(field, models.FileField) for field in SkillListing._meta.fields))


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class MediaLifecycleTests(TestCase):
    def setUp(self):
        self.media = TemporaryDirectory()
        self.addCleanup(self.media.cleanup)
        context = override_settings(MEDIA_ROOT=self.media.name)
        context.enable()
        self.addCleanup(context.disable)
        self.owner = get_user_model().objects.create_user("media_owner")
        self.other = get_user_model().objects.create_user("media_other")
        self.client.force_login(self.owner)

    def post(self, **data):
        return self.client.post(reverse("accounts:profile_edit"), data)

    def picture(self, user=None):
        return UserProfile.objects.get(user=user or self.owner).profile_picture

    def test_valid_formats_get_safe_names_and_replacement_retains_old_files(self):
        previous = []
        for format in ("PNG", "JPEG", "WEBP"):
            response = self.post(profile_picture=picture_file("../../personal." + format.lower(), format=format))
            self.assertEqual(response.status_code, 302)
            field = self.picture()
            self.assertRegex(field.name, r"^profile_pictures/[0-9a-f]{32}\.png$")
            previous.append(field.name)
            self.assertTrue(all(field.storage.exists(name) for name in previous))
        self.assertEqual(len(set(previous)), 3)

    def test_corrupt_and_oversized_uploads_preserve_existing_records(self):
        self.post(profile_picture=picture_file(), bio="Original")
        original = self.picture().name
        from django.core.files.uploadedfile import SimpleUploadedFile
        for image in (SimpleUploadedFile("corrupt.png", b"\x89PNG\r\n\x1a\ntruncated"),
                      picture_file(tail=b"x" * (2 * 1024 * 1024))):
            response = self.post(profile_picture=image, bio="Do not save invalid submission")
            self.assertEqual(response.status_code, 200)
            self.assertIn("profile_picture", response.context["form"].errors)
            self.assertEqual(self.picture().name, original)
            self.assertEqual(UserProfile.objects.get(user=self.owner).bio, "Original")

    def test_unchanged_and_cleared_reference_never_delete_existing_file(self):
        self.post(profile_picture=picture_file())
        original = self.picture()
        self.post(bio="Updated")
        self.assertEqual(self.picture().name, original.name)
        self.post(**{"profile_picture-clear": "on"})
        self.assertFalse(self.picture())
        self.assertTrue(original.storage.exists(original.name))

    def test_missing_file_uses_existing_avatar_placeholder(self):
        UserProfile.objects.filter(user=self.owner).update(profile_picture="profile_pictures/missing.png")
        for route in ("accounts:profile", "accounts:profile_edit"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context["profile_picture_url"])
            self.assertNotContains(response, 'src="/media/profile_pictures/missing.png"')
        self.assertEqual(self.picture().name, "profile_pictures/missing.png")

    def test_storage_write_failure_is_sanitized_and_keeps_original_values(self):
        self.post(profile_picture=picture_file(), bio="Keep")
        original = self.picture()
        with patch.object(original.storage, "save", side_effect=OSError("private-storage-diagnostic")):
            response = self.post(profile_picture=picture_file(), bio="Do not save", first_name="Do not save")
        self.assertEqual(response.status_code, 200)
        self.assertIn("profile_picture", response.context["form"].errors)
        self.assertNotContains(response, "private-storage-diagnostic")
        self.assertEqual(self.picture().name, original.name)
        self.assertEqual(UserProfile.objects.get(user=self.owner).bio, "Keep")
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.first_name, "")
        self.assertTrue(original.storage.exists(original.name))

    def test_owner_is_taken_from_session_and_csrf_is_preserved(self):
        self.post(profile_picture=picture_file())
        original = self.picture().name
        self.client.force_login(self.other)
        self.post(profile_picture=picture_file(), user_id=self.owner.pk)
        self.assertEqual(self.picture(self.owner).name, original)
        self.assertNotEqual(self.picture(self.other).name, original)
        anonymous = Client().post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()})
        self.assertEqual(anonymous.status_code, 302)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()}).status_code, 403)
        self.assertEqual(self.picture(self.owner).name, original)

    def test_avatar_exists_errors_fall_back_without_modifying_reference(self):
        self.post(profile_picture=picture_file())
        original = self.picture()
        with patch.object(original.storage, "exists", side_effect=OSError("private-storage-diagnostic")):
            response = self.client.get(reverse("accounts:profile"))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["profile_picture_url"])
        self.assertEqual(self.picture().name, original.name)

    @override_settings(STORAGES={"default": {"BACKEND": "accounts.test_media_readiness.MemoryMediaStorage"},
                                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
    def test_profile_upload_and_display_work_without_storage_path(self):
        response = self.post(profile_picture=picture_file())
        self.assertEqual(response.status_code, 302)
        picture = self.picture()
        with self.assertRaises(NotImplementedError):
            picture.path
        self.assertTrue(picture.storage.exists(picture.name))
        self.assertContains(self.client.get(reverse("accounts:profile")), picture.url)
