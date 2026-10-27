"""Google code flow only. Existing SkillSwap authentication remains authoritative."""
import secrets

import jwt
from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.providers.base import AuthProcess
from allauth.socialaccount.providers.google.views import GoogleOAuth2Adapter, _verify_and_decode
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from allauth.socialaccount.providers.oauth2.views import OAuth2CallbackView
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import connection, transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST

from .email_services import can_access, public_link, send_template
from .models import EmailVerification
from .identity import google_names

User = get_user_model()
FAILURE = "Google sign-in could not be completed. Try again or use your existing SkillSwap login and recovery options."


def google_available():
    return all(value and not value.startswith("<") for value in (
        settings.GOOGLE_OAUTH_CLIENT_ID, settings.GOOGLE_OAUTH_CLIENT_SECRET,
    ))


def refuse(request):
    messages.error(request, FAILURE)
    return redirect("accounts:login")


class SkillSwapAccountAdapter(DefaultAccountAdapter):
    def login(self, request, user):
        # Keep normal requests on the verification-aware backend, including its
        # select_related cache. Do not replace existing password/session behavior.
        if not user.is_active or not can_access(user):
            raise ImmediateHttpResponse(refuse(request))
        login(request, user, backend="accounts.backends.VerificationStateBackend")

    def respond_user_inactive(self, request, user):
        return refuse(request)


class SkillSwapSocialAdapter(DefaultSocialAccountAdapter):
    def on_authentication_error(self, request, provider, **kwargs):
        # Never show provider exception text, tokens or account existence details.
        raise ImmediateHttpResponse(refuse(request))

    def pre_social_login(self, request, sociallogin):
        if (request.user.is_authenticated
                or sociallogin.state.get("process") != AuthProcess.LOGIN
                or sociallogin.account.provider != "google"):
            raise ImmediateHttpResponse(refuse(request))
        if sociallogin.is_existing:
            if not sociallogin.user.is_active or not can_access(sociallogin.user):
                raise ImmediateHttpResponse(refuse(request))
        elif User.objects.filter(email__iexact=sociallogin.user.email).exists():
            # Includes inactive/unverified and legacy users: never email-link.
            raise ImmediateHttpResponse(refuse(request))

    def save_user(self, request, sociallogin, form=None):
        # Callback holds the same lock as manual signup, before lookup and save.
        user = sociallogin.user
        user.email = user.email.strip().lower()
        while True:
            user.username = "member_" + secrets.token_hex(10)
            if not User.objects.filter(username__iexact=user.username).exists():
                break
        user.set_unusable_password()
        user.is_active = True
        sociallogin.save(request)  # Existing profile and welcome-credit signals.
        now = timezone.now()
        state = EmailVerification.objects.create(
            user=user, email=user.email, legacy_access=False, verified_at=now,
        )
        try:
            send_template("welcome", user.email, {"user": user, "login_url": public_link("accounts:login")})
        except Exception:
            # A failed welcome delivery must not leave a partial signup/credits.
            # Raise outside allauth's response exception handling to roll back.
            raise GoogleSignupDeliveryError from None
        state.welcome_sent_at = now
        state.save(update_fields=["welcome_sent_at"])
        return user


class GoogleSignupDeliveryError(Exception):
    pass


class VerifiedGoogleAdapter(GoogleOAuth2Adapter):
    @sensitive_variables()
    def complete_login(self, request, app, token, **kwargs):
        credential = kwargs["response"].get("id_token")
        if not credential:
            raise OAuth2Error("Missing ID token")
        try:
            if jwt.get_unverified_header(credential).get("alg") != "RS256":
                raise OAuth2Error("Unsupported ID token algorithm")
        except jwt.PyJWTError:
            raise OAuth2Error("Invalid ID token") from None
        # Allauth verifies Google's signature, issuer, audience and expiry.
        data = _verify_and_decode(app, credential, verify_signature=True)
        nonce = getattr(request, "google_oauth_nonce", "")
        if (not all(key in data for key in ("sub", "iss", "aud", "exp", "iat"))
                or not isinstance(data["sub"], str) or not 1 <= len(data["sub"]) <= 191
                or data.get("email_verified") is not True
                or not nonce or not isinstance(data.get("nonce"), str)
                or not constant_time_compare(nonce, data["nonce"])
                or (data.get("azp") is not None and data["azp"] != app.client_id)
                or (isinstance(data["aud"], list) and len(data["aud"]) > 1 and data.get("azp") != app.client_id)):
            raise OAuth2Error("Invalid Google identity")
        try:
            email = data.get("email", "").strip().lower()
            validate_email(email)
            if len(email) > 254:
                raise ValidationError("Invalid email")
        except (AttributeError, ValidationError):
            raise OAuth2Error("Invalid Google identity") from None
        data["email"] = email
        sociallogin = self.get_provider().sociallogin_from_response(request, data)
        # Only validated public names go into Django's existing name fields.
        sociallogin.user.first_name, sociallogin.user.last_name = google_names(data)
        # Do not persist bearer/ID tokens, pictures or raw claim payloads.
        sociallogin.account.extra_data = {"sub": data["sub"]}
        return sociallogin


class GoogleCallbackView(OAuth2CallbackView):
    def _get_state(self, request, provider):
        state, response = super()._get_state(request, provider)
        if state:
            request.google_oauth_nonce = (state.get("data") or {}).get("nonce", "")
        return state, response


@never_cache
@require_POST
def google_start(request):
    if not google_available():
        return refuse(request)
    if request.user.is_authenticated:
        return redirect("accounts:dashboard")
    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(next_url, {request.get_host()}, require_https=request.is_secure()):
        next_url = None
    nonce = secrets.token_urlsafe(32)
    provider = SkillSwapSocialAdapter(request).get_provider(request, "google")
    # Fixed process/scopes/parameters: clients cannot request account linking,
    # offline access, elevated scopes or arbitrary authorization parameters.
    return provider.redirect(
        request, AuthProcess.LOGIN, next_url=next_url, data={"nonce": nonce},
        scope=["openid", "email", "profile"],
        auth_params={"access_type": "online", "nonce": nonce},
    )


@never_cache
@require_GET
@sensitive_variables()
def google_callback(request):
    if not google_available():
        return refuse(request)
    if request.user.is_authenticated:
        return redirect("accounts:dashboard")
    try:
        with transaction.atomic():
            # Serialize public account creation, including simultaneous manual
            # signup and independent callbacks for the same Google subject.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [724901583])
            return GoogleCallbackView.adapter_view(VerifiedGoogleAdapter)(request)
    except GoogleSignupDeliveryError:
        return refuse(request)
