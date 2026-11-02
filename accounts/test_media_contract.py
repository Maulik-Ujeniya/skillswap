"""Contract fixtures are in memory; no provider, filesystem path or deletion API."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.storage import InMemoryStorage, storages
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .media import MediaStorageError, stored_picture_url
from .models import UserProfile
from .test_media_readiness import MemoryMediaStorage
from .test_profiles import picture_file


class ContractStorage(MemoryMediaStorage):
    failure = None

    def _save(self, name, content):
        if self.failure == "write":
            raise MediaStorageError("synthetic-private-provider-diagnostic")
        result = super()._save(name, content)
        if self.failure == "partial-write":
            raise MediaStorageError("synthetic-private-provider-diagnostic")
        return result

    def exists(self, name):
        if self.failure == "exists":
            raise MediaStorageError("synthetic-private-provider-diagnostic")
        return super().exists(name)

    def url(self, name):
        if self.failure == "url":
            raise MediaStorageError("synthetic-private-provider-diagnostic")
        return super().url(name)

    def _open(self, name, mode="rb"):
        if self.failure == "read":
            raise MediaStorageError("synthetic-private-provider-diagnostic")
        return super()._open(name, mode)


class StoredKeyTests(SimpleTestCase):
    def test_unsafe_keys_are_rejected_before_any_backend_operation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        for name in ("../private.png", "/private.png", "C:/private.png", "profile_pictures/../../private.png",
                     "profile_pictures\\private.png", "bad\x00.png", ""):
            backend = Mock()
            picture = SimpleNamespace(name=name, storage=backend, url="https://media.example.invalid/image.png")
            with self.subTest(name=name):
                self.assertIsNone(stored_picture_url(picture))
                backend.exists.assert_not_called()

    def test_valid_legacy_key_is_not_renamed_or_required_to_be_a_uuid(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        backend = Mock()
        backend.exists.return_value = True
        picture = SimpleNamespace(name="profile_pictures/legacy photo.jpg", storage=backend,
                                  url="https://media.example.invalid/legacy%20photo.jpg")
        self.assertEqual(stored_picture_url(picture), picture.url)
        backend.exists.assert_called_once_with("profile_pictures/legacy photo.jpg")
        self.assertEqual(picture.name, "profile_pictures/legacy photo.jpg")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", STORAGES={
    "default": {"BACKEND": "accounts.test_media_contract.ContractStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
})
class ProfileStorageContractTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("contract_owner")
        self.other = get_user_model().objects.create_user("contract_other")
        self.client.force_login(self.owner)
        self.storage = storages["default"]
        self.storage.memory = InMemoryStorage()
        self.storage.failure = None
        self.assertEqual(self.post(profile_picture=picture_file(), bio="Original").status_code, 302)
        self.original = UserProfile.objects.get(user=self.owner).profile_picture.name
        self.sentinel = self.storage.save("unrelated/keep.png", picture_file())

    def post(self, **data):
        return self.client.post(reverse("accounts:profile_edit"), data)

    def profile(self):
        return UserProfile.objects.get(user=self.owner)

    def test_upload_and_read_use_storage_api_without_path(self):
        with self.assertRaises(NotImplementedError):
            self.profile().profile_picture.path
        with self.storage.open(self.original, "rb") as content:
            self.assertTrue(content.read().startswith(b"\x89PNG"))
        self.assertContains(self.client.get(reverse("accounts:profile")), self.storage.url(self.original))

    def test_expected_metadata_and_url_failures_render_safely_without_reference_changes(self):
        for failure in ("exists", "url"):
            self.storage.failure = failure
            for route in ("accounts:profile", "accounts:profile_edit"):
                response = self.client.get(reverse(route))
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "synthetic-private-provider-diagnostic")
                self.assertIsNone(response.context["profile_picture_url"])
            self.assertEqual(self.profile().profile_picture.name, self.original)
        self.storage.failure = None
        self.assertTrue(self.storage.exists(self.original))

    def test_write_and_partial_write_failures_keep_database_and_previous_files(self):
        for failure in ("write", "partial-write"):
            self.storage.failure = failure
            response = self.post(profile_picture=picture_file(), bio="Do not commit", first_name="Do not commit")
            self.assertEqual(response.status_code, 200)
            self.assertIn("profile_picture", response.context["form"].errors)
            self.assertNotContains(response, "synthetic-private-provider-diagnostic")
            self.assertEqual(self.profile().profile_picture.name, self.original)
            self.assertEqual(self.profile().bio, "Original")
            self.owner.refresh_from_db()
            self.assertEqual(self.owner.first_name, "")
        self.storage.failure = None
        self.assertTrue(self.storage.exists(self.original))
        self.assertTrue(self.storage.exists(self.sentinel))
        self.assertEqual(len(self.storage.memory.listdir("profile_pictures")[1]), 2)

    def test_missing_image_is_a_fallback_without_rewriting_the_key(self):
        UserProfile.objects.filter(user=self.owner).update(profile_picture="profile_pictures/missing.png")
        for route in ("accounts:profile", "accounts:profile_edit"):
            response = self.client.get(reverse(route))
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context["profile_picture_url"])
        self.assertEqual(self.profile().profile_picture.name, "profile_pictures/missing.png")

    def test_replace_and_clear_never_call_delete_or_remove_unrelated_files(self):
        with patch.object(self.storage, "delete", side_effect=AssertionError("Deletion forbidden")) as delete:
            self.assertEqual(self.post(profile_picture=picture_file()).status_code, 302)
            replacement = self.profile().profile_picture.name
            self.assertNotEqual(replacement, self.original)
            self.assertEqual(self.post(**{"profile_picture-clear": "on"}).status_code, 302)
            self.assertFalse(self.profile().profile_picture)
        delete.assert_not_called()
        for name in (self.original, replacement, self.sentinel):
            self.assertTrue(self.storage.exists(name))

    def test_owner_isolation_and_invalid_upload_leave_original_reference(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        response = self.post(profile_picture=SimpleUploadedFile("invalid.png", b"not an image"))
        self.assertIn("profile_picture", response.context["form"].errors)
        self.client.force_login(self.other)
        self.assertEqual(self.post(profile_picture=picture_file(), user_id=self.owner.pk).status_code, 302)
        self.assertEqual(self.profile().profile_picture.name, self.original)
        self.assertNotEqual(UserProfile.objects.get(user=self.other).profile_picture.name, self.original)
        self.assertEqual(Client().post(reverse("accounts:profile_edit"), {"profile_picture": picture_file()}).status_code, 302)

    def test_object_read_failure_uses_explicit_adapter_exception_without_altering_objects(self):
        self.storage.failure = "read"
        with self.assertRaises(MediaStorageError):
            self.storage.open(self.original, "rb")
        self.storage.failure = None
        self.assertTrue(self.storage.exists(self.original))
        self.assertEqual(self.profile().profile_picture.name, self.original)
