from io import BytesIO

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile, UploadedFile
from PIL import Image, ImageOps

from .forms import BootstrapFormMixin
from .models import UserProfile
from .validators import validate_picture_size
from .media import stored_picture_url


class PictureLink:
    """Presentation-only reference: do not display internal storage keys."""
    def __init__(self, url):
        self.url = url

    def __str__(self):
        return "Current profile image"


class ProfilePictureInput(forms.ClearableFileInput):
    def get_context(self, name, value, attrs):
        # Resolve once: intermittent storage failures must not produce a link
        # whose initial-state check disagrees with its displayed URL.
        url = stored_picture_url(value)
        return super().get_context(name, PictureLink(url) if url else None, attrs)


class ProfileForm(BootstrapFormMixin, forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=False, label="First / display name",
                                widget=forms.TextInput(attrs={"autocomplete": "given-name"}))
    last_name = forms.CharField(max_length=150, required=False,
                               widget=forms.TextInput(attrs={"autocomplete": "family-name"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.user_id:
            self.initial.update(first_name=self.instance.user.first_name, last_name=self.instance.user.last_name)

    def clean_first_name(self):
        return self.clean_display_name("first_name")

    def clean_last_name(self):
        return self.clean_display_name("last_name")

    def clean_display_name(self, field):
        from .identity import clean_name
        value = self.cleaned_data[field]
        if value and not clean_name(value):
            raise forms.ValidationError("Use a readable name, without email addresses or markup.")
        return clean_name(value)

    class Meta:
        model = UserProfile
        fields = ("first_name", "last_name", "bio", "location", "profile_picture", "skills", "interests")
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 4}),
            "location": forms.TextInput(attrs={"autocomplete": "address-level2"}),
            "profile_picture": ProfilePictureInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
            "skills": forms.Textarea(attrs={"rows": 3}),
            "interests": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {
            "bio": "A little about you. Up to 1,000 characters.",
            "profile_picture": "Optional JPEG, PNG or WebP. Maximum 2 MB and 4,096 × 4,096 pixels.",
            "skills": "What can you share or teach? Up to 1,000 characters.",
            "interests": "What would you like to learn? Up to 1,000 characters.",
        }

    def clean_profile_picture(self):
        picture = self.cleaned_data.get("profile_picture")
        if not isinstance(picture, UploadedFile):
            return picture
        validate_picture_size(picture)
        if picture.image.format not in {"JPEG", "PNG", "WEBP"}:
            raise forms.ValidationError("Choose a JPEG, PNG or WebP picture.")
        if picture.image.width > 4096 or picture.image.height > 4096:
            raise forms.ValidationError("Picture dimensions must not exceed 4,096 × 4,096 pixels.")
        # Re-encode uploads to remove metadata and any appended non-image data.
        try:
            picture.seek(0)
            with Image.open(picture) as original:
                image = ImageOps.exif_transpose(original)
                image.thumbnail((1024, 1024))
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                image = image.convert("RGBA" if has_alpha else "RGB")
                image.info.clear()
                output = BytesIO()
                image.save(output, format="PNG")
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise forms.ValidationError("Choose a valid image file.") from error
        result = SimpleUploadedFile("profile.png", output.getvalue(), content_type="image/png")
        validate_picture_size(result)
        return result
