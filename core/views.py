from django.shortcuts import render
from skills.models import SkillListing


def home(request):
    return render(request, "core/home.html", {
        "featured_listings": SkillListing.objects.filter(is_hidden=False).select_related("owner").order_by("-created_at", "-pk")[:3],
    })
