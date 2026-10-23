from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .models import BarterRequest, BarterSession
from .scheduling_forms import SessionProposalForm
from .scheduling_services import propose_session, respond_to_session
from reviews.models import Review


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def sessions(request, pk):
    barter = get_object_or_404(
        BarterRequest.objects.select_related("sender", "recipient", "requested_skill").filter(
            Q(sender=request.user) | Q(recipient=request.user)
        ), pk=pk,
    )
    if barter.status != BarterRequest.Status.ACCEPTED:
        raise PermissionDenied("Sessions are available only for accepted barter requests.")
    form = SessionProposalForm(request.POST if request.method == "POST" else None, barter=barter)
    if request.method == "POST" and form.is_valid():
        try:
            propose_session(request_id=barter.pk, proposer=request.user, **form.cleaned_data)
        except BarterRequest.DoesNotExist as error:
            raise Http404("Barter request not found.") from error
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Session proposed. The other participant can confirm or decline it.")
            return redirect("barters:sessions", pk=barter.pk)
    return render(request, "barters/sessions.html", {
        "barter": barter, "form": form,
        "session_proposals": barter.session_proposals.select_related("proposed_by", "provider", "learner").annotate(
            has_reviewed=Exists(Review.objects.filter(session_id=OuterRef("pk"), reviewer=request.user)),
        ),
        "current_time": timezone.now(), "time_zone": timezone.get_current_timezone_name(),
    })


@never_cache
@login_required
@require_POST
def session_action(request, pk, action):
    # Scope the lookup as well as the service so unrelated users see no session data.
    proposal = get_object_or_404(
        BarterSession.objects.filter(
            Q(barter_request__sender=request.user) | Q(barter_request__recipient=request.user)
        ), pk=pk,
    )
    status = {"confirm": BarterSession.Status.CONFIRMED, "decline": BarterSession.Status.DECLINED}[action]
    try:
        respond_to_session(session_id=proposal.pk, actor=request.user, status=status)
    except BarterSession.DoesNotExist as error:
        raise Http404("Session proposal not found.") from error
    except ValidationError as error:
        return render(request, "barters/session_error.html", {
            "errors": error.messages, "barter_id": proposal.barter_request_id,
        }, status=409)
    messages.success(request, f"Session {status}.")
    return redirect("barters:sessions", pk=proposal.barter_request_id)
