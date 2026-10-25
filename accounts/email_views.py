from django.contrib import messages
from django.contrib.auth.views import PasswordResetView, PasswordResetConfirmView, PasswordResetDoneView, PasswordResetCompleteView
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from .email_services import EmailDeliveryError, email_origin, request_allowed, send_code, verify_code
from .forms import VerificationForm, ResendForm, RecoveryForm, RecoverySetPasswordForm
from .models import EmailVerification


@sensitive_post_parameters("code")
@never_cache
@require_http_methods(["GET", "POST"])
def verify_email(request):
    form = VerificationForm(request.POST if request.method == "POST" else None,
                            initial={"email": request.session.get("verification_email", "")})
    if request.method == "POST":
        allowed = request_allowed(request, "verify", request.POST.get("email", ""), ip_limit=60, email_limit=20)
        if form.is_valid():
            try:
                success = allowed and verify_code(form.cleaned_data["email"], form.cleaned_data["code"])
            except EmailDeliveryError:
                success = False
            if success:
                request.session.pop("verification_email", None)
                messages.success(request, "Your email is verified. Welcome to SkillSwap! You can now log in.")
                return redirect("accounts:login")
            form.add_error(None, "We could not verify that code. Check it, or request a new code and try again.")
    return render(request, "accounts/verify_email.html", {"form": form})


@never_cache
@require_POST
def resend_code(request):
    form = ResendForm(request.POST)
    email = request.POST.get("email", "")
    allowed = request_allowed(request, "resend", email, ip_limit=20, email_limit=5)
    if form.is_valid() and allowed:
        user_id = EmailVerification.objects.filter(email__iexact=form.cleaned_data["email"], legacy_access=False,
                                                   verified_at__isnull=True).values_list("user_id", flat=True).first()
        if user_id:
            try:
                send_code(user_id)
            except EmailDeliveryError:
                pass
    messages.info(request, "If an account needs verification and sending is available, a code will be emailed. Wait at least 60 seconds before requesting another.")
    return redirect("accounts:verify_email")


@method_decorator(never_cache, name="dispatch")
class RecoveryView(PasswordResetView):
    form_class = RecoveryForm
    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/email/password_reset.txt"
    success_url = reverse_lazy("accounts:password_reset_done")

    def form_valid(self, form):
        if request_allowed(self.request, "reset", form.cleaned_data["email"]):
            domain, https = email_origin()
            form.save(domain_override=domain, use_https=https, request=self.request,
                      from_email=None, email_template_name=self.email_template_name)
        return redirect(self.success_url)


@method_decorator(never_cache, name="dispatch")
class RecoveryDoneView(PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class RecoveryConfirmView(PasswordResetConfirmView):
    form_class = RecoverySetPasswordForm
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")


@method_decorator(never_cache, name="dispatch")
class RecoveryCompleteView(PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"
