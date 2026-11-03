"""Opt-in authenticated image storage. Provider URLs never leave this server."""
import base64
import hashlib
from http.client import HTTPException
from io import BytesIO
import json
from pathlib import PurePosixPath
import re
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPSHandler, HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.core.files.utils import validate_file_name
from django.urls import reverse
from django.views.decorators.debug import sensitive_variables
from PIL import Image

from .media import MediaStorageError

MAX_BYTES = 2 * 1024 * 1024
FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_configuration(cloud, key, secret):
    if (not isinstance(cloud, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,62}', cloud)
            or not isinstance(key, str) or not re.fullmatch(r'[0-9]+', key)
            or not isinstance(secret, str) or not secret or secret.startswith('<')
            or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in secret)):
        raise ImproperlyConfigured('Configure Cloudinary image credentials privately.')


class AuthenticatedProfileStorage(Storage):
    """Relative keys, no filesystem path, no automatic deletion or overwrite."""

    def __init__(self):
        self.cloud = getattr(settings, 'CLOUDINARY_CLOUD_NAME', '')
        self.key = getattr(settings, 'CLOUDINARY_API_KEY', '')
        self.secret = getattr(settings, 'CLOUDINARY_API_SECRET', '')
        validate_configuration(self.cloud, self.key, self.secret)
        self.base = 'https://api.cloudinary.com/v1_1/' + self.cloud

    @staticmethod
    def parts(name):
        if (not isinstance(name, str) or any(c in name for c in '\\:&=?#%')
                or any(ord(c) < 32 or ord(c) == 127 for c in name)):
            raise SuspiciousFileOperation('Invalid profile image key.')
        validate_file_name(name, allow_relative_path=True)
        path = PurePosixPath(name)
        if (str(path) != name or path.parts[:1] != ('profile_pictures',) or len(path.parts) != 2
                or path.suffix.lower() not in FORMATS or len(name) > 100):
            raise SuspiciousFileOperation('Invalid profile image key.')
        return str(path.with_suffix('')), path.suffix.lower().lstrip('.')

    @sensitive_variables()
    def signed(self, params):
        text = '&'.join(f'{key}={params[key]}' for key in sorted(params))
        return {**params, 'signature': hashlib.sha256((text + self.secret).encode()).hexdigest(), 'api_key': self.key}

    @sensitive_variables()
    def request(self, request, limit):
        failure = False
        missing = False
        try:
            opener = build_opener(NoRedirects(), HTTPSHandler(context=ssl.create_default_context()))
            with opener.open(request, timeout=10) as response:
                if response.status not in (200, 201):
                    raise ValueError()
                body = response.read(limit + 1)
                if len(body) > limit:
                    raise ValueError()
                return body
        except HTTPError as error:
            missing = error.code == 404
            try:
                error.close()
            except (OSError, HTTPException):
                pass
            failure = True
        except (OSError, URLError, HTTPException, ValueError):
            failure = True
        if missing:
            raise FileNotFoundError('Profile image is unavailable.') from None
        if failure:
            raise MediaStorageError('Profile image storage is unavailable.') from None

    @sensitive_variables()
    def metadata(self, request):
        raw = self.request(request, 8192)
        try:
            result = json.loads(raw)
            if isinstance(result, dict):
                return result
        except (ValueError, UnicodeError):
            pass
        raise MediaStorageError('Profile image storage is unavailable.') from None

    @staticmethod
    def image_bytes(raw, extension):
        try:
            with Image.open(BytesIO(raw)) as image:
                if (len(raw) > MAX_BYTES or image.format != FORMATS['.' + extension]
                        or max(image.size) > 4096):
                    raise ValueError()
                image.verify()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise MediaStorageError('Profile image storage is unavailable.') from None
        return raw

    @sensitive_variables()
    def _save(self, name, content):
        public_id, extension = self.parts(name)
        if extension != 'png' or not re.fullmatch(r'profile_pictures/[0-9a-f]{32}', public_id):
            raise SuspiciousFileOperation('New profile images require a unique PNG key.')
        content.seek(0)
        raw = self.image_bytes(content.read(MAX_BYTES + 1), extension)
        params = self.signed(dict(public_id=public_id, timestamp=str(int(time.time())),
            type='authenticated', format='png', overwrite='false', allowed_formats='png'))
        boundary = 'skillswap' + uuid4().hex
        chunks = []
        for key, value in params.items():
            chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="profile.png"\r\nContent-Type: image/png\r\n\r\n'.encode(),
                       raw, f'\r\n--{boundary}--\r\n'.encode()])
        request = Request(self.base + '/image/upload', data=b''.join(chunks),
            headers={'Content-Type': 'multipart/form-data; boundary=' + boundary}, method='POST')
        result = self.metadata(request)
        if (result.get('public_id') != public_id or result.get('type') != 'authenticated'
                or result.get('resource_type') != 'image' or result.get('format') != 'png'
                or result.get('existing') is True):
            raise MediaStorageError('Profile image storage is unavailable.')
        return name

    @sensitive_variables()
    def exists(self, name):
        public_id, extension = self.parts(name)
        authorization = base64.b64encode((self.key + ':' + self.secret).encode()).decode()
        try:
            result = self.metadata(Request(self.base + '/resources/image/authenticated/' + quote(public_id, safe=''),
                headers={'Authorization': 'Basic ' + authorization}))
        except FileNotFoundError:
            return False
        if (result.get('public_id') != public_id or result.get('type') != 'authenticated'
                or result.get('resource_type') != 'image' or result.get('format') not in (
                    ('jpg', 'jpeg') if extension in ('jpg', 'jpeg') else (extension,))):
            raise MediaStorageError('Profile image storage is unavailable.')
        return True

    def url(self, name):
        self.parts(name)
        return reverse('accounts:profile_photo', kwargs={'name': name})

    @sensitive_variables()
    def _open(self, name, mode='rb'):
        if mode != 'rb':
            raise ValueError('Profile images are read-only.')
        public_id, extension = self.parts(name)
        now = int(time.time())
        params = self.signed(dict(public_id=public_id, format=extension, type='authenticated',
            timestamp=str(now), expires_at=str(now + 60)))
        # Short-lived signed API URL stays server-side; never redirect a browser to it.
        raw = self.request(Request(self.base + '/image/download?' + urlencode(params)), MAX_BYTES)
        return ContentFile(self.image_bytes(raw, extension), name=name)

    def delete(self, name):
        raise NotImplementedError('Image retention/deletion requires separate approval.')
