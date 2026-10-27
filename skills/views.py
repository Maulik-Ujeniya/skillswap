from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .forms import SkillListingForm, SkillSearchForm
from .models import SkillListing


@require_GET
def skill_list(request):
    search_form = SkillSearchForm(request.GET)
    valid = search_form.is_valid()
    listings = SkillListing.objects.filter(is_hidden=False).select_related("owner").order_by("-created_at", "-pk")
    if valid:
        keyword = search_form.cleaned_data["q"]
        if keyword:
            listings = listings.filter(Q(title__icontains=keyword) | Q(description__icontains=keyword))
        for field in ("category", "proficiency_level", "availability_status"):
            value = search_form.cleaned_data[field]
            if value:
                listings = listings.filter(**{field: value})
    else:
        listings = listings.none()
    return render(request, "skills/skill_list.html", {
        "listings": listings,
        "search_form": search_form,
        "filters_active": valid and any(search_form.cleaned_data.values()),
    })


@never_cache
@login_required
@require_GET
def my_skills(request):
    listings = request.user.skill_listings.select_related("owner")
    return render(request, "skills/my_skills.html", {"listings": listings})


@require_GET
def skill_detail(request, pk):
    visible = Q(is_hidden=False)
    if request.user.is_authenticated:
        visible |= Q(owner=request.user)
    listing = get_object_or_404(SkillListing.objects.select_related("owner").filter(visible), pk=pk)
    return render(request, "skills/skill_detail.html", {"listing": listing})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def skill_create(request):
    form = SkillListingForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        listing = form.save(commit=False)
        listing.owner = request.user
        listing.save()
        messages.success(request, "Your skill listing has been added.")
        return redirect(listing)
    return render(request, "skills/skill_form.html", {"form": form})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def skill_edit(request, pk):
    listing = get_object_or_404(SkillListing, pk=pk, owner=request.user)
    form = SkillListingForm(
        request.POST if request.method == "POST" else None, instance=listing
    )
    if request.method == "POST" and form.is_valid():
        # A concurrent moderation action may have changed this stale instance's
        # visibility. Write only owner-editable fields, never moderator state.
        listing = form.save(commit=False)
        listing.save(update_fields=[*form._meta.fields, "updated_at"])
        messages.success(request, "Your skill listing has been updated.")
        return redirect(listing)
    return render(request, "skills/skill_form.html", {"form": form, "listing": listing})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def skill_delete(request, pk):
    listing = get_object_or_404(SkillListing, pk=pk, owner=request.user)
    if request.method == "POST":
        try:
            # Use the same listing-row lock as barter creation. References remain
            # protected by the model relationships, not just this page's hint.
            with transaction.atomic():
                listing = get_object_or_404(SkillListing.objects.select_for_update(), pk=pk, owner=request.user)
                listing.delete()
        except ProtectedError:
            return render(request, "skills/skill_confirm_delete.html", {
                "listing": listing, "deletion_blocked": True,
            }, status=409)
        messages.success(request, "Your skill listing has been deleted.")
        return redirect("skills:my_skills")
    deletion_blocked = (listing.barter_requests.exists() or listing.offered_barter_requests.exists()
                        or listing.delivery_sessions.exists())
    return render(request, "skills/skill_confirm_delete.html", {
        "listing": listing, "deletion_blocked": deletion_blocked,
    })
