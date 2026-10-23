from django import forms


class ReviewForm(forms.Form):
    rating = forms.TypedChoiceField(
        choices=[("", "Choose a rating")] + [(value, f"{value} star{'s' if value != 1 else ''}") for value in range(1, 6)],
        coerce=int, widget=forms.Select(attrs={"class": "form-select"}),
    )
    text = forms.CharField(required=False, max_length=2000, label="Written review (optional)",
                          widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}))
