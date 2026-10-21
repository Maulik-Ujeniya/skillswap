from django import forms

from .models import SkillListing


class SkillListingForm(forms.ModelForm):
    class Meta:
        model = SkillListing
        fields = ("title", "category", "description", "proficiency_level", "availability_status")
        widgets = {"description": forms.Textarea(attrs={"rows": 6})}
        labels = {"proficiency_level": "Your proficiency", "availability_status": "Availability"}
        help_texts = {
            "title": "A clear title, from 3 to 120 characters.",
            "description": "Describe what you can share or teach, from 10 to 3,000 characters.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
