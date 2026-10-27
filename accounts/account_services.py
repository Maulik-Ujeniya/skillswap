"""Purpose-bound ownership challenges; canonical account data changes only on proof."""
import logging
import secrets
from datetime import timedelta

from allauth.account.models import EmailAddress
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import connection, transaction
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.debug import sensitive_variables

from .email_services import EmailDeliveryError, digest, public_link
from .identity import friendly_name
from .models import EmailVerification
from core.emailing import attach_email_html

User = get_user_model()
logger = logging.getLogger(__name__)


def email_status(user):
    try:
        state = user.email_verification
    except EmailVerification.DoesNotExist:
        state = None
    return {"email_verified": bool(state and state.verified_at
                                   and state.email.casefold() == user.email.casefold()),
            "pending_email": state.pending_email if state else ""}


def masked_address(email):
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}" if domain else ""


def code_digest(user, email, code, purpose="account-email"):
    return digest(f"{user.pk}:{user.password}:{email.casefold()}:{code}", purpose)


@sensitive_variables()
def proof_valid(user, proof):
    # Read fresh evidence, not a cached reverse relation or session-only timestamp.
    state = EmailVerification.objects.filter(user=user).first()
    return bool(state and state.verified_at and state.email.casefold() == user.email.casefold()
                and not state.pending_email and state.expires_at and state.expires_at > timezone.now()
                and isinstance(proof, str) and len(proof) == 64 and state.code_digest
                and constant_time_compare(state.code_digest,
                                          code_digest(user, user.email, proof, "account-grant")))


def address_available(email, user_id):
    return not (User.objects.filter(email__iexact=email).exclude(pk=user_id).exists()
                or EmailAddress.objects.filter(email__iexact=email).exclude(user_id=user_id).exists()
                or EmailVerification.objects.filter(pending_email__iexact=email, expires_at__gt=timezone.now())
                .exclude(code_digest="").exclude(user_id=user_id).exists())


def locked_account(user_id):
    # Serialize address claims with local and Google signup.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [724901583])
    user = User.objects.select_for_update().get(pk=user_id, is_active=True)
    state, _ = EmailVerification.objects.get_or_create(user=user, defaults={"email": user.email})
    state = EmailVerification.objects.select_for_update().get(pk=state.pk)
    if state.email.casefold() != user.email.casefold():
        raise ValidationError("Your account needs an email-state review. No account details were changed.")
    return user, state


@sensitive_variables()
def send_challenge(user, state, email, purpose):
    now = timezone.now()
    if state.sent_at and state.sent_at > now - timedelta(seconds=60):
        raise ValidationError("Wait at least 60 seconds before requesting another code.")
    if not state.send_window_start or state.send_window_start <= now - timedelta(hours=1):
        state.send_window_start, state.send_count = now, 0
    if state.send_count >= 5:
        raise ValidationError("Please try again after the hourly sending limit resets.")
    code = f"{secrets.randbelow(1000000):06d}"
    while constant_time_compare(state.code_digest, code_digest(user, email, code, purpose)):
        code = f"{secrets.randbelow(1000000):06d}"
    state.pending_email = "" if purpose == "password-otp" else email
    state.code_digest = code_digest(user, email, code, purpose)
    state.expires_at, state.attempts = now + timedelta(minutes=10), 0
    state.sent_at, state.send_count = now, state.send_count + 1
    state.save()
    instructions = {
        "account-email": "Confirm your NEW account email. Your current address remains active until confirmation.",
        "verify-current": "Verify ownership of your current account email. This does not authorize a password change.",
        "password-otp": "Authorize password settings using your current verified email. Never share this code.",
    }
    try:
        context = {
            "recipient_name": friendly_name(user), "instructions": instructions[purpose], "code": code,
            "security_headline": {"account-email": "A new address. Still securely you.",
                                  "verify-current": "Your email. Your proof.",
                                  "password-otp": "Keep your account in your hands."}[purpose],
            "security_note": "Your current email remains active until confirmation." if purpose == "account-email"
                             else "This code only authorizes the action you requested.",
            "action_url": public_link("accounts:account_password" if purpose == "password-otp" else "accounts:account_email"),
        }
        message = EmailMultiAlternatives(
            "SkillSwap account security code",
            render_to_string("accounts/email/security_code.txt", context),
            settings.DEFAULT_FROM_EMAIL, [email],
        )
        result = attach_email_html(message, "accounts/email/security_code.html", context, user=user).send()
        if result != 1:
            raise EmailDeliveryError
    except Exception:
        raise EmailDeliveryError from None


@transaction.atomic
@sensitive_variables()
def request_email_challenge(*, user_id, email, password="", proof=None, verify_current=False):
    user, state = locked_account(user_id)
    email = email.strip().lower()
    validate_email(email)
    same = email.casefold() == user.email.casefold()
    if verify_current:
        if not same or state.verified_at:
            raise ValidationError("Current-email verification is unavailable or already complete.")
    elif same:
        raise ValidationError("This is already your current email. Enter a different NEW email address.")
    if len(email) > 254 or not address_available(email, user.pk):
        raise ValidationError("That address cannot be used. Check it or choose another.")
    if user.has_usable_password():
        if not user.check_password(password):
            raise ValidationError("Check your current password and try again.")
    elif verify_current or not proof_valid(user, proof):
        raise ValidationError("Use Method B in Password settings to prove ownership of your current VERIFIED email first. If it is unverified, use secure account recovery or contact support.")
    # Sending a replacement challenge consumes any prior email authorization.
    send_challenge(user, state, email, "verify-current" if verify_current else "account-email")
    return True


@sensitive_variables()
def consume_code(user, state, code, purpose, email):
    if (not state.code_digest or not state.expires_at or state.expires_at <= timezone.now()
            or state.attempts >= 5):
        return False
    state.attempts += 1
    if not constant_time_compare(state.code_digest, code_digest(user, email, code, purpose)):
        if state.attempts >= 5:
            state.code_digest = ""
        state.save(update_fields=["attempts", "code_digest"])
        return False
    return True


def clear_challenge(state):
    state.pending_email, state.code_digest, state.expires_at = "", "", None
    state.save(update_fields=["pending_email", "code_digest", "expires_at"])


def notify_previous_address(address):
    # Post-commit failure cannot undo a successful ownership change. Log no transport details.
    try:
        context = {"action_url": public_link("accounts:account_email"),
                   "recovery_url": public_link("accounts:password_reset")}
        message = EmailMultiAlternatives("SkillSwap account email changed",
            render_to_string("accounts/email/email_changed.txt", context), settings.DEFAULT_FROM_EMAIL, [address])
        result = attach_email_html(message, "accounts/email/email_changed.html", context).send()
        if result != 1:
            logger.warning("Account email security notice was not submitted")
    except Exception:
        logger.warning("Account email security notice was not submitted")


@transaction.atomic
@sensitive_variables()
def confirm_account_email(*, user_id, code, verify_current=False):
    user, state = locked_account(user_id)
    if not state.pending_email:
        return None
    same = state.pending_email.casefold() == user.email.casefold()
    if same != verify_current or (verify_current and state.verified_at):
        return None
    if not consume_code(user, state, code, "verify-current" if verify_current else "account-email", state.pending_email):
        return None
    if not address_available(state.pending_email, user.pk):
        return None
    old_verified = bool(state.verified_at)
    old_address = user.email
    if not verify_current:
        user.email = state.pending_email
        user.save(update_fields=["email"])
    EmailAddress.objects.filter(user=user).delete()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    state.email, state.verified_at, state.legacy_access = user.email, timezone.now(), False
    state.save(update_fields=["email", "verified_at", "legacy_access"])
    clear_challenge(state)
    if not verify_current and old_verified:
        transaction.on_commit(lambda: notify_previous_address(old_address))
    return user


@transaction.atomic
@sensitive_variables()
def request_password_code(*, user_id):
    user, state = locked_account(user_id)
    if not state.verified_at or not user.email or not address_available(user.email, user.pk):
        raise ValidationError("Method B requires a unique CURRENT VERIFIED email. A pending or unverified address cannot authorize password changes.")
    send_challenge(user, state, user.email, "password-otp")


@transaction.atomic
@sensitive_variables()
def confirm_password_code(*, user_id, code):
    user, state = locked_account(user_id)
    if not state.verified_at or state.pending_email or not address_available(user.email, user.pk):
        return None
    if not consume_code(user, state, code, "password-otp", user.email):
        return None
    grant = secrets.token_hex(32)
    state.code_digest = code_digest(user, user.email, grant, "account-grant")
    state.expires_at, state.attempts = timezone.now() + timedelta(minutes=10), 0
    state.save(update_fields=["code_digest", "expires_at", "attempts"])
    return grant


@transaction.atomic
@sensitive_variables()
def save_account_password(*, user_id, data, proof=None, use_email=False):
    from .account_forms import AccountPasswordForm, GooglePasswordForm
    user, state = locked_account(user_id)
    if use_email:
        authorized = proof_valid(user, proof)
        form = GooglePasswordForm(user, data=data)
    else:
        authorized = user.has_usable_password()
        form = AccountPasswordForm(user, data=data)
    valid = form.is_valid()
    if not authorized:
        form.add_error(None, "Verify your current email code first. Authorization may have expired or already been used.")
    if authorized and valid:
        user = form.save()
        clear_challenge(state)
        return user, form
    return None, form
