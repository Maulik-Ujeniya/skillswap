"""Small storage-API helpers; never require a local filesystem path."""
from django.core.exceptions import SuspiciousFileOperation


def profile_picture_url(profile):
    return stored_picture_url(profile.profile_picture)


def stored_picture_url(picture):
    if not picture:
        return None
    try:
        return picture.url if picture.storage.exists(picture.name) else None
    except (OSError, ValueError, NotImplementedError, SuspiciousFileOperation):
        return None
