from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Notification


@never_cache
@login_required
@require_GET
def inbox(request):
    items = Notification.objects.filter(recipient=request.user).select_related("barter", "session")
    page = Paginator(items, 20).get_page(request.GET.get("page"))
    return render(request, "notifications/inbox.html", {"page_obj": page})


@never_cache
@login_required
@require_POST
def mark_read(request, pk):
    item = get_object_or_404(Notification, pk=pk, recipient=request.user)
    now = timezone.now()
    Notification.objects.filter(pk=item.pk, recipient=request.user, is_read=False).update(
        is_read=True, read_at=now, updated_at=now,
    )
    # Ignore caller-supplied next/destination parameters entirely.
    return redirect("notifications:inbox")


@never_cache
@login_required
@require_GET
def open_notification(request, pk):
    item = get_object_or_404(Notification.objects.select_related("barter", "session"), pk=pk, recipient=request.user)
    if not item.destination_available:
        return render(request, "notifications/unavailable.html", status=410)
    return redirect(item.destination)
