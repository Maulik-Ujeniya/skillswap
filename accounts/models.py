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
