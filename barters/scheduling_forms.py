from django import forms
from django.utils import timezone
from skills.models import SkillListing


class DeliveredSkillChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.title} — provider: {obj.owner.username}"


class SessionProposalForm(forms.Form):
    delivered_skill = DeliveredSkillChoiceField(queryset=SkillListing.objects.none(), widget=forms.Select(attrs={"class": "form-select"}), label="Skill being delivered")
    duration_hours = forms.IntegerField(min_value=1, max_value=8, widget=forms.NumberInput(attrs={"class": "form-control", "step": 1}), help_text="1–8 whole hours. The learner pays 1 credit per completed hour.")
    scheduled_for = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "class": "form-control", "step": "60"},
        ),
    )

    def __init__(self, *args, barter=None, **kwargs):
        super().__init__(*args, **kwargs)
        if barter is not None:
            self.fields["delivered_skill"].queryset = SkillListing.objects.filter(
                pk__in=[barter.requested_skill_id, barter.offered_skill_id]
            ).select_related("owner")
        self.fields["delivered_skill"].help_text = "The selected skill's owner provides it; the other participant is the learner and pays the credits."
        zone = timezone.get_current_timezone_name()
        self.fields["scheduled_for"].label = f"Session date and time ({zone})"
        self.fields["scheduled_for"].help_text = f"Choose a future time. Enter the time in {zone}."

    def clean_scheduled_for(self):
        value = self.cleaned_data["scheduled_for"]
        if value <= timezone.now():
            raise forms.ValidationError("Choose a future session date and time.")
        return value
