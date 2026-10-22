from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from barters.models import BarterSession
from .models import Wallet
from .services import confirm_completion


@never_cache
@login_required
@require_GET
def wallet(request):
    wallet = get_object_or_404(Wallet, user=request.user)
    page = Paginator(wallet.transactions.all(), 25).get_page(request.GET.get("page"))
    return render(request, "credits/wallet.html", {"wallet": wallet, "page_obj": page})


@never_cache
@login_required
@require_POST
def complete_session(request, pk):
    session = get_object_or_404(BarterSession.objects.filter(
        Q(barter_request__sender=request.user) | Q(barter_request__recipient=request.user)
    ), pk=pk)
    try:
        result = confirm_completion(session_id=session.pk, actor=request.user)
    except ValidationError as error:
        return render(request, "barters/session_error.html", {
            "errors": error.messages, "barter_id": session.barter_request_id,
        }, status=409)
    messages.success(request, "Session completed and credits transferred." if result.settled_at
                     else "Your completion is recorded. Waiting for the other participant.")
    return redirect("barters:sessions", pk=session.barter_request_id)
