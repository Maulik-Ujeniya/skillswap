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
def profile_photo(request, name):
    """Authorize every cloud image read; never disclose a provider URL."""
    from django.contrib import admin
    from django.core.files.storage import storages
    from django.core.exceptions import SuspiciousFileOperation
    from django.http import FileResponse, Http404
    from django.utils.cache import patch_vary_headers
    from .cloudinary_storage import AuthenticatedProfileStorage

    storage = storages['default']
    if not request.user.is_active or not isinstance(storage, AuthenticatedProfileStorage):
        raise Http404
    try:
        storage.parts(name)
    except SuspiciousFileOperation:
        raise Http404 from None
    owner = UserProfile.objects.filter(user=request.user, profile_picture=name).exists()
    if not owner:
        config = admin.site._registry[UserProfile]
        profile = config.get_queryset(request).filter(profile_picture=name).first() if admin.site.has_permission(request) else None
        if profile is None or not config.has_view_permission(request, profile):
            raise Http404
    try:
        content = storage.open(name, 'rb')
    except FileNotFoundError:
        raise Http404 from None
    except OSError:
        from django.http import HttpResponse
        return HttpResponse('Profile image temporarily unavailable.', status=503)
    extension = storage.parts(name)[1]
    response = FileResponse(content, content_type='image/' + ('jpeg' if extension == 'jpg' else extension),
                            filename='profile-image.' + extension)
    response['Cross-Origin-Resource-Policy'] = 'same-origin'
    patch_vary_headers(response, ('Cookie',))
    return response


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
