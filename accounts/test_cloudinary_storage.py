"""Synthetic files and mocked HTTPS only. Never contact Cloudinary."""
import hashlib
from io import BytesIO
import json
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured, SuspiciousFileOperation
from django.core.files.storage import storages
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from core import test_deployment, test_production_preflight
from .cloudinary_storage import AuthenticatedProfileStorage, MAX_BYTES, NoRedirects
from .media import MediaStorageError
from .models import UserProfile
from .test_profiles import picture_file

BACKEND = 'accounts.cloudinary_storage.AuthenticatedProfileStorage'
CREDENTIALS = dict(CLOUDINARY_CLOUD_NAME='synthetic-cloud', CLOUDINARY_API_KEY='123456',
                   CLOUDINARY_API_SECRET='synthetic-secret')
KEY = 'profile_pictures/' + 'a' * 32 + '.png'


def metadata(name=KEY):
    return dict(public_id=name[:-4], type='authenticated', resource_type='image', format='png')


@override_settings(**CREDENTIALS)
class CloudinaryStorageTests(SimpleTestCase):
    def setUp(self):
        self.storage = AuthenticatedProfileStorage()

    def test_configuration_is_explicit_and_sanitized_and_development_unchanged(self):
        for extra in ({'CLOUDINARY_CLOUD_NAME': 'https://unsafe.invalid'},
                      {'CLOUDINARY_API_KEY': ''}, {'CLOUDINARY_API_SECRET': '<placeholder>'}):
            with self.subTest(extra=extra), override_settings(**extra), self.assertRaises(ImproperlyConfigured) as error:
                AuthenticatedProfileStorage()
            self.assertNotIn('synthetic-secret', str(error.exception))
        values = test_deployment.ProductionSettingsTests().load(DJANGO_DEBUG='true')
        self.assertEqual(values['STORAGES']['default']['BACKEND'], 'django.core.files.storage.FileSystemStorage')
        with self.assertRaises(ImproperlyConfigured):
            test_deployment.ProductionSettingsTests().load(DJANGO_MEDIA_STORAGE_BACKEND=BACKEND,
                CLOUDINARY_CLOUD_NAME='synthetic-cloud', CLOUDINARY_API_KEY='123456', CLOUDINARY_API_SECRET='')

    def test_preflight_checks_credentials_without_provider_access(self):
        fixture = test_production_preflight.ProductionPreflightTests()
        stores = {'default': {'BACKEND': BACKEND}, 'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'}}
        with fixture.production(STORAGES=stores, **CREDENTIALS), patch('accounts.cloudinary_storage.build_opener') as transport:
            self.assertIn('EXTERNAL [media]', fixture.run_scan())
            with override_settings(CLOUDINARY_API_SECRET=''):
                self.assertIn('ERROR [media-credentials]', fixture.run_scan(blocked=True))
            transport.assert_not_called()

    def test_signature_matches_documented_sorted_sha256_parameters(self):
        signed = self.storage.signed({'timestamp': '1315060510', 'public_id': 'sample_image'})
        expected = hashlib.sha256(b'public_id=sample_image&timestamp=1315060510synthetic-secret').hexdigest()
        self.assertEqual(signed['signature'], expected)
        self.assertNotIn('synthetic-secret', json.dumps(signed))

    def test_upload_forces_authenticated_png_no_overwrite_and_no_provider_url_returned(self):
        with patch.object(self.storage, 'request', return_value=json.dumps(metadata()).encode()) as send:
            self.assertEqual(self.storage._save(KEY, picture_file()), KEY)
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.cloudinary.com/v1_1/synthetic-cloud/image/upload')
        self.assertEqual(request.get_method(), 'POST')
        body = request.data
        for name, value in ((b'type', b'authenticated'), (b'overwrite', b'false'), (b'format', b'png')):
            self.assertIn(b'name="' + name + b'"\r\n\r\n' + value + b'\r\n', body)
        self.assertNotIn(b'synthetic-secret', body)
        self.assertNotIn('cloudinary.com', self.storage.url(KEY))
        with self.assertRaises(NotImplementedError):
            self.storage.path(KEY)

    def test_unsafe_keys_and_unvalidated_uploads_do_not_reach_transport(self):
        with patch.object(self.storage, 'request') as send:
            for name in ('../private.png', '/profile_pictures/x.png', 'profile_pictures/a/../b.png',
                         'profile_pictures\\x.png', 'other/x.png', 'profile_pictures/x.svg', 'C:/private.png'):
                with self.subTest(name=name), self.assertRaises(SuspiciousFileOperation):
                    self.storage.url(name)
            with self.assertRaises(MediaStorageError):
                self.storage._save(KEY, BytesIO(b'not a png'))
            send.assert_not_called()

    def test_wrong_upload_identity_or_delivery_type_is_not_saved(self):
        for extra in ({'type': 'upload'}, {'type': 'private'}, {'public_id': 'other'}, {'existing': True}):
            with self.subTest(extra=extra), patch.object(self.storage, 'request', return_value=json.dumps({**metadata(), **extra}).encode()), \
                    self.assertRaises(MediaStorageError):
                self.storage._save(KEY, picture_file())

    def test_metadata_stays_authenticated_and_missing_objects_are_not_found(self):
        with patch.object(self.storage, 'request', return_value=json.dumps(metadata()).encode()) as send:
            self.assertTrue(self.storage.exists(KEY))
        request = send.call_args.args[0]
        self.assertIn('/resources/image/authenticated/', request.full_url)
        self.assertTrue(request.get_header('Authorization').startswith('Basic '))
        with patch.object(self.storage, 'request', side_effect=FileNotFoundError):
            self.assertFalse(self.storage.exists(KEY))

    def test_download_url_is_short_lived_authenticated_server_only(self):
        image = picture_file().read()
        with patch('accounts.cloudinary_storage.time.time', return_value=1000), \
                patch.object(self.storage, 'request', return_value=image) as send:
            with self.storage.open(KEY) as result:
                self.assertEqual(result.read(), image)
        request = send.call_args.args[0]
        parsed = urlsplit(request.full_url)
        self.assertEqual((parsed.scheme, parsed.netloc, parsed.path),
            ('https', 'api.cloudinary.com', '/v1_1/synthetic-cloud/image/download'))
        params = parse_qs(parsed.query)
        self.assertEqual(params['type'], ['authenticated'])
        self.assertEqual(params['expires_at'], ['1060'])
        self.assertNotIn('synthetic-secret', request.full_url)
        self.assertEqual(send.call_args.args[1], MAX_BYTES)
        with self.assertRaises(NotImplementedError):
            self.storage.delete(KEY)

    def test_https_timeout_redirect_and_bounded_response_policy(self):
        from urllib.request import Request
        response = Mock(status=200)
        response.read.return_value = b'{}'
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        with patch('accounts.cloudinary_storage.build_opener', return_value=opener) as build:
            self.assertEqual(self.storage.request(Request(self.storage.base), 8192), b'{}')
        opener.open.assert_called_once()
        self.assertEqual(opener.open.call_args.kwargs['timeout'], 10)
        self.assertIsInstance(build.call_args.args[0], NoRedirects)
        self.assertIsNone(NoRedirects().redirect_request(None, None, 302, None, None, 'https://unsafe.invalid'))
        response.read.assert_called_once_with(8193)
        response.read.return_value = b'x' * 8193
        with patch('accounts.cloudinary_storage.build_opener', return_value=opener), self.assertRaises(MediaStorageError):
            self.storage.request(Request(self.storage.base), 8192)

    def test_provider_errors_and_failing_http_cleanup_are_sanitized(self):
        from urllib.request import Request
        errors = [URLError('synthetic-secret'), HTTPError(self.storage.base, 302, 'synthetic-secret', {}, None),
                  HTTPError(self.storage.base, 401, 'synthetic-secret', {}, None)]
        for error in errors:
            if isinstance(error, HTTPError):
                error.close = Mock(side_effect=OSError('synthetic-secret'))
            with patch('accounts.cloudinary_storage.build_opener') as build, self.assertRaises(MediaStorageError) as failure:
                build.return_value.open.side_effect = error
                self.storage.request(Request(self.storage.base), 8192)
            self.assertNotIn('synthetic-secret', str(failure.exception))
        with patch.object(self.storage, 'request', return_value=b'<html>bad</html>'), self.assertRaises(MediaStorageError):
            self.storage.metadata(Request(self.storage.base))


@override_settings(**CREDENTIALS, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    STORAGES={'default': {'BACKEND': BACKEND}, 'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
class PrivatePhotoAccessTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user('private_owner')
        self.other = get_user_model().objects.create_user('private_other')
        self.staff = get_user_model().objects.create_user('private_staff', is_staff=True)
        self.client.force_login(self.owner)
        self.storage = storages['default']
        self.objects = {}
        self.partial_failure = False
        def provider(request, limit):
            if request.get_method() == 'POST':
                # Extract only the synthetic public_id from our real multipart request.
                import re
                public_id = re.search(br'name="public_id"\r\n\r\n([^\r]+)', request.data)[1].decode()
                self.objects[public_id + '.png'] = picture_file().read()
                if self.partial_failure:
                    raise MediaStorageError('Provider submission acknowledgement unavailable.')
                return json.dumps(metadata(public_id + '.png')).encode()
            if '/resources/image/authenticated/' in request.full_url:
                from urllib.parse import unquote
                key = unquote(request.full_url.rsplit('/', 1)[1]) + '.png'
                if key not in self.objects:
                    raise FileNotFoundError()
                return json.dumps(metadata(key)).encode()
            params = parse_qs(urlsplit(request.full_url).query)
            return self.objects[params['public_id'][0] + '.' + params['format'][0]]
        self.transport = patch.object(self.storage, 'request', side_effect=provider).start()
        self.addCleanup(patch.stopall)
        self.assertEqual(self.upload().status_code, 302)
        self.original = UserProfile.objects.get(user=self.owner).profile_picture.name
        self.url = self.storage.url(self.original)

    def upload(self, **extra):
        return self.client.post(reverse('accounts:profile_edit'), {'profile_picture': picture_file(), **extra})

    def test_owner_gets_bytes_not_redirect_and_responses_are_not_cached(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), self.objects[self.original])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('Cookie', response['Vary'])
        self.assertEqual(response['Content-Type'], 'image/png')
        self.assertNotIn('Location', response)
        self.assertNotContains(self.client.get(reverse('accounts:profile')), 'api.cloudinary.com')

    def test_other_user_anonymous_and_staff_without_permission_cannot_read(self):
        for user in (self.other, self.staff, None):
            client = Client()
            if user:
                client.force_login(user)
            before = self.transport.call_count
            response = client.get(self.url)
            self.assertEqual(response.status_code, 404 if user else 302)
            self.assertEqual(self.transport.call_count, before)

    def test_existing_profile_admin_view_or_change_permission_is_preserved(self):
        for permission in ('view_userprofile', 'change_userprofile'):
            self.staff.user_permissions.set([Permission.objects.get(codename=permission)])
            client = Client()
            client.force_login(self.staff)
            response = client.get(self.url)
            self.assertEqual(response.status_code, 200)
            b''.join(response.streaming_content)
        self.other.user_permissions.add(Permission.objects.get(codename='view_userprofile'))
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_public_profile_never_exposes_photo_or_provider_urls(self):
        response = Client().get(reverse('reviews:profile', args=[self.owner.pk]))
        self.assertNotContains(response, self.url)
        self.assertNotContains(response, 'cloudinary.com')

    def test_replace_clear_revoke_old_route_without_deleting_objects(self):
        with patch.object(self.storage, 'delete', side_effect=AssertionError('No deletion')):
            self.assertEqual(self.upload().status_code, 302)
            replacement = UserProfile.objects.get(user=self.owner).profile_picture.name
            self.assertEqual(self.client.get(self.url).status_code, 404)
            self.assertEqual(self.client.post(reverse('accounts:profile_edit'), {'profile_picture-clear': 'on'}).status_code, 302)
            self.assertEqual(self.client.get(self.storage.url(replacement)).status_code, 404)
        self.assertIn(self.original, self.objects)
        self.assertIn(replacement, self.objects)

    def test_failed_upload_and_failed_read_preserve_database_and_old_image(self):
        with patch.object(self.storage, '_save', side_effect=MediaStorageError('neutral')):
            response = self.upload(bio='Not committed', first_name='Not committed')
            self.assertContains(response, 'Image storage is temporarily unavailable')
        profile = UserProfile.objects.get(user=self.owner)
        self.owner.refresh_from_db()
        self.assertEqual(profile.profile_picture.name, self.original)
        self.assertEqual(profile.bio, '')
        self.assertEqual(self.owner.first_name, '')
        with patch.object(self.storage, '_open', side_effect=MediaStorageError('synthetic-private-details')):
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, 503)
            self.assertNotContains(response, 'synthetic-private-details', status_code=503)
            self.assertIn('no-store', response['Cache-Control'])

    def test_partial_provider_write_keeps_old_reference_and_retains_orphan(self):
        self.partial_failure = True
        with patch.object(self.storage, 'delete', side_effect=AssertionError('No destructive cleanup')):
            response = self.upload(bio='Not committed')
        self.assertContains(response, 'Image storage is temporarily unavailable')
        profile = UserProfile.objects.get(user=self.owner)
        self.assertEqual(profile.profile_picture.name, self.original)
        self.assertEqual(profile.bio, '')
        self.assertEqual(len(self.objects), 2)
        self.assertIn(self.original, self.objects)

    def test_missing_and_unsafe_reads_and_non_get_methods_are_rejected(self):
        with patch.object(self.storage, '_open', side_effect=FileNotFoundError()):
            self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.assertEqual(self.client.get('/profile/photo/profile_pictures/../../unrelated.png').status_code, 404)

    @override_settings(STORAGES={'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
    def test_cloud_route_does_not_replace_existing_local_media_delivery(self):
        self.assertEqual(self.client.get(self.url).status_code, 404)
