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


class SkillSearchForm(forms.Form):
    q = forms.CharField(
        label="Keyword", required=False, max_length=200,
        widget=forms.TextInput(attrs={"placeholder": "Search skill titles and descriptions"}),
    )
    category = forms.ChoiceField(
        required=False, choices=[("", "All categories"), *SkillListing.Category.choices],
    )
    proficiency_level = forms.ChoiceField(
        label="Proficiency level", required=False,
        choices=[("", "All levels"), *SkillListing.Proficiency.choices],
    )
    availability_status = forms.ChoiceField(
        label="Availability", required=False,
        choices=[("", "All availability"), *SkillListing.Availability.choices],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
