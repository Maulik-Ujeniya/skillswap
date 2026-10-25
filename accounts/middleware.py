from django.contrib.auth import logout
from django.shortcuts import redirect

from .email_services import can_access


class VerificationAccessMiddleware:
    """Keep existing sessions valid; also guard against manual activation of pending users."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not can_access(request.user):
            logout(request)
            return redirect("accounts:verify_email")
        return self.get_response(request)
