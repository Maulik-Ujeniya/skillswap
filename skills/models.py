from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinLengthValidator
from django.db import models
from django.urls import reverse


def validate_not_whitespace(value):
    if not value.strip():
        raise ValidationError("Enter text containing more than just whitespace.")


class SkillListing(models.Model):
    class Category(models.TextChoices):
        TECHNOLOGY = "technology", "Technology"
        DESIGN = "design", "Design & creative"
        LANGUAGES = "languages", "Languages"
        MUSIC = "music", "Music & performing arts"
        ACADEMICS = "academics", "Academic subjects"
        HOME = "home", "Home & cooking"
        CRAFTS = "crafts", "Crafts & making"
        FITNESS = "fitness", "Fitness & wellbeing"
        OTHER = "other", "Other"

    class Proficiency(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"
        EXPERT = "expert", "Expert"

    class Availability(models.TextChoices):
        AVAILABLE = "available", "Available"
        LIMITED = "limited", "Limited availability"
        UNAVAILABLE = "unavailable", "Currently unavailable"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="skill_listings"
    )
    title = models.CharField(
        max_length=120, validators=[MinLengthValidator(3), validate_not_whitespace]
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    description = models.TextField(
        max_length=3000, validators=[MinLengthValidator(10), validate_not_whitespace]
    )
    proficiency_level = models.CharField(max_length=20, choices=Proficiency.choices)
    availability_status = models.CharField(
        max_length=20, choices=Availability.choices, default=Availability.AVAILABLE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_hidden = models.BooleanField(default=False, db_default=False, help_text="Hidden from public discovery by moderation.")

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("skills:detail", kwargs={"pk": self.pk})
