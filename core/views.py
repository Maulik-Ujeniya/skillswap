from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from skills.models import SkillListing


@never_cache
@require_GET
def healthz(request):
    """Process liveness only: no session, database or provider inspection."""
    return HttpResponse("ok\n", content_type="text/plain")


def home(request):
    return render(request, "core/home.html", {
        "featured_listings": SkillListing.objects.filter(is_hidden=False).select_related("owner").order_by("-created_at", "-pk")[:3],
    })
