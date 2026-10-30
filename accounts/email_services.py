"""Small synchronous email workflows. Never log email bodies, codes or transport errors."""
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from .models import EmailRateLimit, EmailVerification
from .identity import friendly_name
from core.emailing import attach_email_html

User = get_user_model()


def digest(value, purpose):
    return salted_hmac("skillswap.email." + purpose, value, algorithm="sha256").hexdigest()


@transaction.atomic
def permit(action, identifier, limit):
    key = digest(identifier, action)
    # Lock during lookup as well as update, including when expired buckets are
    # concurrently removed by the bounded maintenance command.
    bucket, _ = EmailRateLimit.objects.select_for_update().get_or_create(
        key=key, defaults={"window_start": timezone.now()})
    now = timezone.now()
    if bucket.window_start <= now - timedelta(hours=1):
        bucket.window_start, bucket.count = now, 0
    allowed = bucket.count < limit
    if allowed:
        bucket.count += 1
    bucket.save(update_fields=["window_start", "count"])
    return allowed


def request_allowed(request, action, email="", ip_limit=20, email_limit=5):
    # REMOTE_ADDR only: untrusted forwarded headers cannot evade throttling.
    ip_ok = permit(action + ".ip", request.META.get("REMOTE_ADDR", "unknown"), ip_limit)
    if not ip_ok:
        return False
    email_ok = permit(action + ".email", email.strip().casefold(), email_limit) if email else True
    return ip_ok and email_ok


def send_template(kind, recipient, context):
    user = context.get("user")
    context = {**context, "recipient_name": friendly_name(user) if user else "there"}
    if kind == "welcome":
        from credits.models import CreditTransaction
        context.update(
            dashboard_url=public_link("accounts:dashboard"),
            welcome_credits=CreditTransaction.objects.filter(
                wallet__user=user, kind=CreditTransaction.Kind.WELCOME,
            ).values_list("amount", flat=True).first() if user else None,
        )
    message = EmailMultiAlternatives(
        {"verification": "Verify your SkillSwap email", "welcome": "Welcome to SkillSwap"}[kind],
        render_to_string(f"accounts/email/{kind}.txt", context),
        settings.DEFAULT_FROM_EMAIL, [recipient],
    )
    attach_email_html(message, f"accounts/email/{kind}.html", context, user=user)
    # No console logging, including when SMTP raises an exception containing credentials.
    if message.send() != 1:
        raise EmailDeliveryError


class EmailDeliveryError(Exception):
    pass


def public_link(name):
    return settings.PUBLIC_BASE_URL.rstrip("/") + reverse(name)


def can_access(user):
    # select_related() populates this cache for the normal backend. The reverse
    # descriptor also caches a missing relation; legacy sessions query at most once.
    try:
        state = user.email_verification
    except EmailVerification.DoesNotExist:
        state = None
    return not state or state.legacy_access or bool(
        state.verified_at and state.email.casefold() == user.email.casefold()
    )


@transaction.atomic
@sensitive_variables()
def send_code(user_id):
    # Consistent lock ordering with verification and normal user updates.
    user = User.objects.select_for_update().get(pk=user_id)
    state = EmailVerification.objects.select_for_update().get(user=user)
    now = timezone.now()
    if state.legacy_access or state.verified_at or state.email.casefold() != user.email.casefold():
        return False
    if state.sent_at and state.sent_at > now - timedelta(seconds=60):
        return False
    if not state.send_window_start or state.send_window_start <= now - timedelta(hours=1):
        state.send_window_start, state.send_count = now, 0
    if state.send_count >= 5:
        return False
    code = f"{secrets.randbelow(1000000):06d}"
    while constant_time_compare(state.code_digest, digest(f"{state.pk}:{state.email}:{code}", "otp")):
        code = f"{secrets.randbelow(1000000):06d}"
    state.code_digest = digest(f"{state.pk}:{state.email}:{code}", "otp")
    state.expires_at, state.attempts = now + timedelta(minutes=10), 0
    state.sent_at, state.send_count = now, state.send_count + 1
    state.save()
    try:
        send_template("verification", state.email, {"user": user, "code": code, "verify_url": public_link("accounts:verify_email")})
    except Exception:
        # Roll back replacement codes and cooldown when delivery fails.
        raise EmailDeliveryError from None
    return True


@transaction.atomic
@sensitive_variables()
def verify_code(email, code):
    user_id = EmailVerification.objects.filter(email__iexact=email, legacy_access=False).values_list("user_id", flat=True).first()
    if not user_id:
        return False
    user = User.objects.select_for_update().get(pk=user_id)
    state = EmailVerification.objects.select_for_update().get(user=user)
    now = timezone.now()
    if (state.verified_at or not state.code_digest or not state.expires_at
            or state.expires_at <= now or state.attempts >= 5
            or state.email.casefold() != user.email.casefold()):
        return False
    state.attempts += 1
    candidate = digest(f"{state.pk}:{state.email}:{code}", "otp")
    if not constant_time_compare(state.code_digest, candidate):
        if state.attempts >= 5:
            state.code_digest = ""
        state.save(update_fields=["attempts", "code_digest"])
        return False
    try:
        if not state.welcome_sent_at:
            send_template("welcome", state.email, {"user": user, "login_url": public_link("accounts:login")})
            state.welcome_sent_at = now
    except Exception:
        # Fail closed: a transport error must not activate the account.
        raise EmailDeliveryError from None
    state.verified_at, state.code_digest, state.expires_at = now, "", None
    state.save()
    user.is_active = True
    user.save(update_fields=["is_active"])
    return True


def email_origin():
    origin = urlsplit(settings.PUBLIC_BASE_URL)
    return origin.netloc, origin.scheme == "https"
