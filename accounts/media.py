"""Small storage-API helpers; never require a local filesystem path."""


def profile_picture_url(profile):
    picture = profile.profile_picture
    if not picture:
        return None
    try:
        return picture.url if picture.storage.exists(picture.name) else None
    except (OSError, ValueError, NotImplementedError):
        return None
