from io import BytesIO

from django import forms
from django.core.files.uploadedfile import SimpleUploadedFile, UploadedFile
from PIL import Image, ImageOps

from .forms import BootstrapFormMixin
from .models import UserProfile
from .validators import validate_picture_size


class ProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = UserProfile
        fields = ("bio", "location", "profile_picture", "skills", "interests")
        widgets = {
            "bio": forms.Textarea(attrs={"rows": 4}),
            "location": forms.TextInput(attrs={"autocomplete": "address-level2"}),
            "profile_picture": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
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
