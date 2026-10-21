from django.core.exceptions import ValidationError


def validate_picture_size(value):
    if value.size > 2 * 1024 * 1024:
        raise ValidationError("Choose a picture no larger than 2 MB.")
