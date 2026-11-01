from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .models import UserProfile
from .profile_forms import ProfileForm
from .media import profile_picture_url


@never_cache
@login_required
@require_GET
def profile_detail(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    from .account_services import email_status
    return render(request, "accounts/profile_detail.html", {"profile": profile,
        "profile_picture_url": profile_picture_url(profile), **email_status(request.user)})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def profile_edit(request):
    # Ownership comes only from the authenticated session, never from form data.
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    picture_url = profile_picture_url(profile)
    form = ProfileForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        instance=profile,
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                form.save()
                request.user.first_name = form.cleaned_data["first_name"]
                request.user.last_name = form.cleaned_data["last_name"]
                request.user.save(update_fields=["first_name", "last_name"])
        except OSError:
            profile.refresh_from_db()
            form.add_error("profile_picture", "Image storage is temporarily unavailable. Please try again.")
        else:
            messages.success(request, "Your profile has been updated.")
            return redirect("accounts:profile")
    return render(request, "accounts/profile_edit.html", {"form": form, "profile_picture_url": picture_url})
