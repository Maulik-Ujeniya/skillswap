from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class VerificationStateBackend(ModelBackend):
    """Fetch current verification state with each session's normal user lookup."""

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
