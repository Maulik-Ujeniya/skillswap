import re
from datetime import timezone as datetime_timezone
from zoneinfo import ZoneInfo

from django import forms
from django.utils import timezone
from skills.models import SkillListing
from .scheduling_timezones import display_timezone, timezone_choices


class DisplayTimezoneForm(forms.Form):
    display_timezone = forms.ChoiceField(label="Scheduling timezone",
        widget=forms.Select(attrs={"class": "form-select", "data-scheduling-timezone": ""}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["display_timezone"].choices = timezone_choices()


class LocalSessionDateTimeField(forms.DateTimeField):
    """Interpret a datetime-local value only in its explicitly displayed IANA zone."""
    display_zone = "Asia/Kolkata"

    def to_python(self, value):
        if value and (not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", value)):
            raise forms.ValidationError("Enter a local date and time using the displayed timezone.", code="invalid")
        # Django rejects both nonexistent spring-forward and ambiguous fall-back times.
        with timezone.override(ZoneInfo(self.display_zone)):
            result = super().to_python(value)
        return result.astimezone(datetime_timezone.utc) if result else result


class DeliveredSkillChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.title} — provider: {obj.owner.username}"


class SessionProposalForm(forms.Form):
    delivered_skill = DeliveredSkillChoiceField(queryset=SkillListing.objects.none(), widget=forms.Select(attrs={"class": "form-select"}), label="Skill being delivered")
    duration_hours = forms.IntegerField(min_value=1, max_value=8, widget=forms.NumberInput(attrs={"class": "form-control", "step": 1}), help_text="1–8 whole hours. The learner pays 1 credit per completed hour.")
    input_timezone = forms.ChoiceField(required=False, widget=forms.HiddenInput)
    scheduled_for = LocalSessionDateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local", "class": "form-control", "step": "60"},
        ),
    )

    def __init__(self, *args, barter=None, display_zone=None, **kwargs):
        super().__init__(*args, **kwargs)
        fallback = display_timezone(display_zone or timezone.get_current_timezone_name())
        zone = display_timezone(self.data.get(self.add_prefix("input_timezone")) or fallback) if self.is_bound else fallback
        self.fields["input_timezone"].choices = timezone_choices()
        self.initial["input_timezone"] = zone
        self.fields["scheduled_for"].display_zone = zone
        if barter is not None:
            self.fields["delivered_skill"].queryset = SkillListing.objects.filter(
                pk__in=[barter.requested_skill_id, barter.offered_skill_id]
            ).select_related("owner")
        self.fields["delivered_skill"].help_text = "The selected skill's owner provides it; the other participant is the learner and pays the credits."
        self.fields["scheduled_for"].label = f"Session date and time ({zone})"
        self.fields["scheduled_for"].help_text = f"Choose a future time. Enter the time in {zone}. If clocks change, choose an unambiguous time; skipped or repeated local times are rejected."

    def clean_scheduled_for(self):
        value = self.cleaned_data["scheduled_for"]
        if value <= timezone.now():
            raise forms.ValidationError("Choose a future session date and time.")
        return value
