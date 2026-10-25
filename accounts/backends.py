from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import PermissionDenied
from django.db.models import Q


class VerificationStateBackend(ModelBackend):
    """Fetch current verification state with each session's normal user lookup."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None or password is None:
            return None
        User = get_user_model()
        identifier = username.strip()
        if not identifier:
            User().set_password(password)
            raise PermissionDenied
        candidates = list(User.objects.select_related("email_verification").filter(
            Q(username=identifier) | Q(email__iexact=identifier)
        )[:3])
        if len(candidates) != 1:
            User().set_password(password)  # Match the password-hashing work for unknown users.
            # Stop the fallback ModelBackend from accepting an ambiguous identifier.
            raise PermissionDenied
        user = candidates[0]
        from .email_services import can_access
        if user.check_password(password) and self.user_can_authenticate(user) and can_access(user):
            return user
        raise PermissionDenied

    async def aauthenticate(self, request, username=None, password=None, **kwargs):
        from asgiref.sync import sync_to_async
        return await sync_to_async(self.authenticate, thread_sensitive=True)(
            request, username=username, password=password, **kwargs,
        )

    def get_user(self, user_id):
        User = get_user_model()
        try:
            user = User._default_manager.select_related("email_verification").get(pk=user_id)
        except User.DoesNotExist:
            return None
        return user if self.user_can_authenticate(user) else None

    async def aget_user(self, user_id):
        User = get_user_model()
        try:
            user = await User._default_manager.select_related("email_verification").aget(pk=user_id)
        except User.DoesNotExist:
            return None
        return user if self.user_can_authenticate(user) else None
