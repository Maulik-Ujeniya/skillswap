from pathlib import Path
from uuid import uuid4

from django.conf import settings
from django.db import models

from .validators import validate_picture_size


def profile_picture_path(instance, filename):
    return f"profile_pictures/{uuid4().hex}{Path(filename).suffix.lower()}"


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    bio = models.TextField(max_length=1000, blank=True)
    location = models.CharField("City / location", max_length=100, blank=True)
    profile_picture = models.ImageField(
        upload_to=profile_picture_path, blank=True, validators=[validate_picture_size]
    )
    skills = models.TextField(max_length=1000, blank=True)
    interests = models.TextField(max_length=1000, blank=True)

    def __str__(self):
        return f"{self.user.get_username()}'s profile"


class EmailVerification(models.Model):
    """Truthful email evidence, separate from grandfathered account access."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                               related_name="email_verification")
    email = models.EmailField(max_length=254, db_index=True)
    pending_email = models.EmailField(max_length=254, blank=True, default="", editable=False)
    legacy_access = models.BooleanField(default=True, editable=False)
    verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    code_digest = models.CharField(max_length=64, blank=True, editable=False)
    expires_at = models.DateTimeField(null=True, editable=False)
    attempts = models.PositiveSmallIntegerField(default=0, editable=False)
    sent_at = models.DateTimeField(null=True, editable=False)
    send_window_start = models.DateTimeField(null=True, editable=False)
    send_count = models.PositiveSmallIntegerField(default=0, editable=False)
    welcome_sent_at = models.DateTimeField(null=True, editable=False)


class EmailRateLimit(models.Model):
    """Shared database-backed hourly limits; identifiers are keyed digests."""

    key = models.CharField(max_length=64, unique=True)
    window_start = models.DateTimeField()
    count = models.PositiveIntegerField(default=0)
