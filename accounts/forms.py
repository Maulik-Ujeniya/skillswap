from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm, UserChangeForm, PasswordResetForm, SetPasswordForm, UsernameField
from django.contrib.auth import get_user_model
from django.contrib.admin.forms import AdminAuthenticationForm


class BootstrapFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"


class RegistrationForm(BootstrapFormMixin, UserCreationForm):
    email = forms.EmailField(
        max_length=254,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    class Meta(UserCreationForm.Meta):
        fields = ("username", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        return email


class LoginThrottleMixin:
    """Share database-backed attempt budgets across member and admin login."""
    def clean(self):
        from .email_services import request_allowed
        if self.request and not request_allowed(self.request, "login", self.cleaned_data.get("username", ""),
                                                ip_limit=30, email_limit=10):
            raise self.get_invalid_login_error()
        return super().clean()


class LoginForm(LoginThrottleMixin, BootstrapFormMixin, AuthenticationForm):
    username = UsernameField(label="Email or username", max_length=254,
                               widget=forms.TextInput(attrs={"autocomplete": "username"}))


class ThrottledAdminAuthenticationForm(LoginThrottleMixin, AdminAuthenticationForm):
    """Keep Django's active/staff validation and admin-specific error messages."""


class AccountChangeForm(UserChangeForm):
    """Do not detach gated accounts from their proven/pending email address."""

    def clean_email(self):
        email = self.cleaned_data.get("email", "")
        if self.instance.pk:
            from .models import EmailVerification
            bound_email = EmailVerification.objects.filter(
                user_id=self.instance.pk, legacy_access=False,
            ).values_list("email", flat=True).first()
            # A different address needs a separate ownership-proof workflow.
            # Allow restoration to the bound address after an out-of-band edit,
            # and preserve the current case-insensitive matching policy.
            if bound_email is not None and email.casefold() != bound_email.casefold():
                raise forms.ValidationError(
                    "This account requires email verification. Keep its original "
                    "verification email address; changing to another address is not supported here.",
                    code="verification_email_locked",
                )
        return email


class VerificationForm(BootstrapFormMixin, forms.Form):
    email = forms.EmailField(max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    code = forms.RegexField(r"^[0-9]{6}$", min_length=6, max_length=6, label="Six-digit verification code",
                           widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}),
                           error_messages={"invalid": "Enter the six digits from your email."})


class ResendForm(BootstrapFormMixin, forms.Form):
    email = forms.EmailField(max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))


class RecoveryForm(BootstrapFormMixin, PasswordResetForm):
    def get_users(self, email):
        # Legacy duplicate email addresses are never merged or used for reset.
        users = list(get_user_model().objects.filter(email__iexact=email))
        if len(users) != 1:
            return []
        from .email_services import can_access
        user = users[0]
        return [user] if user.is_active and user.has_usable_password() and can_access(user) else []

    def send_mail(self, subject_template_name, email_template_name, context, from_email,
                  to_email, html_email_template_name=None):
        from django.core.mail import EmailMultiAlternatives
        from django.template.loader import render_to_string
        from django.urls import reverse
        from core.emailing import attach_email_html
        # Django's default implementation logs transport tracebacks. Do not expose
        # SMTP diagnostics or account identifiers through that logging path.
        try:
            data = {**context, "reset_url": context["protocol"] + "://" + context["domain"] + reverse(
                "accounts:password_reset_confirm", kwargs={"uidb64": context["uid"], "token": context["token"]}),
                "reset_summary": [("Link expiry", "One hour"), ("One-time link", "Stops working after your password changes")]}
            message = EmailMultiAlternatives("Reset your SkillSwap password",
                                            render_to_string(email_template_name, context), from_email, [to_email])
            attach_email_html(message, "accounts/email/password_reset.html", data, user=context.get("user")).send()
        except Exception:
            pass


class RecoverySetPasswordForm(BootstrapFormMixin, SetPasswordForm):
    pass
