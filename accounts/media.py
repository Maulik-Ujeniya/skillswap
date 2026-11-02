"""Small storage-API helpers; never require a local filesystem path."""
from pathlib import PureWindowsPath

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.utils import validate_file_name


class MediaStorageError(OSError):
    """Future adapters normalize expected provider failures to this safe boundary.

    Views/helpers already handle OSError without exposing its message. Do not
    translate unexpected programming/database errors into a storage failure.
    """


def profile_picture_url(profile):
    return stored_picture_url(profile.profile_picture)


def stored_picture_url(picture):
    if not picture:
        return None
    try:
        name = picture.name
        if not isinstance(name, str) or "\\" in name or "\x00" in name or PureWindowsPath(name).drive:
            return None
        validate_file_name(name, allow_relative_path=True)
        return picture.url if picture.storage.exists(picture.name) else None
    except (OSError, ValueError, NotImplementedError, SuspiciousFileOperation):
        return None
