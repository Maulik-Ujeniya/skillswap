from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .account_forms import AccountCodeForm, AccountEmailForm, AccountPasswordForm, GooglePasswordForm
from .account_services import (confirm_account_email, confirm_password_code, email_status, masked_address,
                               proof_valid, request_email_challenge, request_password_code, save_account_password)
from .email_services import EmailDeliveryError, request_allowed


@sensitive_post_parameters("current_password", "code")
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def account_email(request):
    action = request.POST.get("action", "") if request.method == "POST" else ""
    confirming = action in {"confirm", "confirm_current"}
    form = AccountEmailForm(request.POST if action == "send" else None)
    current_form = AccountEmailForm(request.POST if action == "verify_current" else None,
                                   initial={"email": request.user.email}, prefix="current")
    # Current-address selection is server-owned, never a caller-selected destination.
    current_form.fields.pop("email")
    current_form.fields["current_password"].required = True
    current_form.fields["current_password"].help_text = "Prove ownership using your current password."
    code_form = AccountCodeForm(request.POST if confirming else None)
    if request.method == "POST":
        active_form = code_form if confirming else current_form if action == "verify_current" else form
        if action not in {"send", "confirm", "verify_current", "confirm_current"}:
            active_form.add_error(None, "Choose an available account action.")
        elif active_form.is_valid():
            allowed = request_allowed(request, "account-email-confirm" if confirming else "account-email-send",
                                      str(request.user.pk), ip_limit=60, email_limit=20 if confirming else 5)
            if not allowed:
                active_form.add_error(None, "Too many attempts. Please try again later.")
            else:
                try:
                    if confirming:
                        user = confirm_account_email(user_id=request.user.pk, code=code_form.cleaned_data["code"],
                                                     verify_current=action == "confirm_current")
                        if not user:
                            active_form.add_error(None, "We could not verify that code. Check it or request a new code.")
                        else:
                            request.session.pop("account_email_proof", None)
                            messages.success(request, "Your account email is verified. Your profile and credits are unchanged.")
                            return redirect("accounts:account_email")
                    else:
                        request_email_challenge(user_id=request.user.pk,
                            email=request.user.email if action == "verify_current" else form.cleaned_data["email"],
                            password=active_form.cleaned_data["current_password"],
                            proof=request.session.get("account_email_proof"), verify_current=action == "verify_current")
                        request.session.pop("account_email_proof", None)
                        messages.success(request, "A code was sent to the requested address. Your current email stays in place until you confirm.")
                        return redirect("accounts:account_email")
                except EmailDeliveryError:
                    active_form.add_error(None, "The code could not be sent. Your current email is unchanged; try again later.")
                except ValidationError as error:
                    active_form.add_error(None, error)
    status = email_status(request.user)
    pending_current = bool(status["pending_email"] and status["pending_email"].casefold() == request.user.email.casefold())
    return render(request, "accounts/account_email.html", {
        "form": form, "current_form": current_form, "code_form": code_form, **status,
        "masked_pending_email": masked_address(status["pending_email"]), "pending_current": pending_current,
        "email_proof_valid": proof_valid(request.user, request.session.get("account_email_proof")),
    })


@sensitive_post_parameters("old_password", "new_password1", "new_password2", "code")
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def account_password(request):
    action = request.POST.get("action", "password") if request.method == "POST" else ""
    form = AccountPasswordForm(request.user, data=request.POST if action == "password" else None, prefix=None)
    email_form = GooglePasswordForm(request.user, data=request.POST if action == "email_password" else None, auto_id="email_%s")
    code_form = AccountCodeForm(request.POST if action == "verify_code" else None)
    error = ""
    if request.method == "POST":
        if action not in {"password", "send_code", "verify_code", "email_password"}:
            error = "Choose an available password action."
        elif not request_allowed(request, "password-" + action, str(request.user.pk), ip_limit=30, email_limit=10):
            error = "Too many attempts. Please try again later."
        else:
            try:
                if action == "send_code":
                    request_password_code(user_id=request.user.pk)
                    request.session.pop("account_email_proof", None)
                    request.session["password_code_sent"] = True
                    messages.success(request, "A password-settings code was sent to your current verified email. It expires in 10 minutes.")
                    return redirect("accounts:account_password")
                elif action == "verify_code":
                    if code_form.is_valid():
                        grant = confirm_password_code(user_id=request.user.pk, code=code_form.cleaned_data["code"])
                        if grant:
                            request.session["account_email_proof"] = grant
                            request.session.pop("password_code_sent", None)
                            messages.success(request, "Email ownership confirmed. Set a password or authorize one email change within 10 minutes.")
                            return redirect("accounts:account_password")
                        code_form.add_error(None, "Invalid, expired or already-used code. Request a new code if needed.")
                else:
                    user, checked_form = save_account_password(user_id=request.user.pk, data=request.POST,
                        proof=request.session.get("account_email_proof"), use_email=action == "email_password")
                    if user:
                        update_session_auth_hash(request, user)
                        request.session.pop("account_email_proof", None)
                        request.session.pop("password_code_sent", None)
                        messages.success(request, "Your password has been updated. Other sessions will need to sign in again.")
                        return redirect("accounts:profile")
                    if action == "email_password":
                        email_form = checked_form
                        email_form.auto_id = "email_%s"
                    else:
                        form = checked_form
            except EmailDeliveryError:
                error = "The code could not be sent. Your password is unchanged; try again later."
            except ValidationError as exc:
                error = " ".join(exc.messages)
    return render(request, "accounts/account_password.html", {
        "form": form, "email_form": email_form, "code_form": code_form, "account_error": error,
        "email_authorized": proof_valid(request.user, request.session.get("account_email_proof")),
        "code_sent": request.session.get("password_code_sent", False), **email_status(request.user),
        "passwordless": not request.user.has_usable_password(),
    })
