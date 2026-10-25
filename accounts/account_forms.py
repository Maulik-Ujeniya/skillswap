from django import forms
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm

from .forms import BootstrapFormMixin


class AccountEmailForm(BootstrapFormMixin, forms.Form):
    email = forms.EmailField(max_length=254, label="New email address",
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    current_password = forms.CharField(required=False,
                                      help_text="Required if your account has a password. Google-only accounts must first use Method B in Password settings.", widget=forms.PasswordInput(
        attrs={"autocomplete": "current-password"}))


class AccountCodeForm(BootstrapFormMixin, forms.Form):
    code = forms.RegexField(r"^[0-9]{6}$", label="Six-digit code", max_length=6,
                           widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}))


class AccountPasswordForm(BootstrapFormMixin, PasswordChangeForm):
    pass


class GooglePasswordForm(BootstrapFormMixin, SetPasswordForm):
    pass
