from django import forms

from skills.models import SkillListing


class BarterRequestForm(forms.Form):
    offered_skill = forms.ModelChoiceField(
        queryset=SkillListing.objects.none(), required=False,
        empty_label="No skill offered",
        help_text="Optional: select one of your own skills to offer.",
    )
    message = forms.CharField(
        max_length=500, widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Introduce yourself and explain your request. Up to 500 characters.",
    )

    def __init__(self, *args, sender, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["offered_skill"].queryset = SkillListing.objects.filter(owner=sender, is_hidden=False)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-select" if isinstance(field.widget, forms.Select) else "form-control"


class BarterMessageForm(forms.Form):
    content = forms.CharField(
        label="Message", max_length=2000,
        widget=forms.Textarea(attrs={"rows": 4, "class": "form-control"}),
        help_text="Write up to 2,000 characters. Refresh the page to see new messages.",
    )
