from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .models import BarterRequest, BarterSession
from .scheduling_forms import DisplayTimezoneForm, SessionProposalForm
from .scheduling_services import propose_session, respond_to_session
from .scheduling_timezones import SESSION_TIMEZONE_KEY, display_timezone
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
    action = request.POST.get("action", "propose") if request.method == "POST" else ""
    if action not in {"", "timezone", "propose"}:
        return HttpResponseBadRequest("Choose a valid scheduling action.")
    zone = display_timezone(request.session.get(SESSION_TIMEZONE_KEY))
    if action == "propose":
        # Bind conversion to the zone shown in that particular tab, not a later preference.
        zone = display_timezone(request.POST.get("input_timezone") or zone)
    zone_form = DisplayTimezoneForm(request.POST if action == "timezone" else None,
                                   initial={"display_timezone": zone})
    if action == "timezone" and zone_form.is_valid():
        request.session[SESSION_TIMEZONE_KEY] = zone_form.cleaned_data["display_timezone"]
        return redirect("barters:sessions", pk=barter.pk)
    form = SessionProposalForm(request.POST if action == "propose" else None, barter=barter, display_zone=zone)
    if action == "propose" and form.is_valid():
        try:
            propose_session(request_id=barter.pk, proposer=request.user,
                scheduled_for=form.cleaned_data["scheduled_for"], delivered_skill=form.cleaned_data["delivered_skill"],
                duration_hours=form.cleaned_data["duration_hours"])
        except BarterRequest.DoesNotExist as error:
            raise Http404("Barter request not found.") from error
        except ValidationError as error:
            form.add_error(None, error.messages)
        else:
            messages.success(request, "Session proposed. The other participant can confirm or decline it.")
            return redirect("barters:sessions", pk=barter.pk)
    return render(request, "barters/sessions.html", {
        "barter": barter, "form": form, "timezone_form": zone_form,
        "session_proposals": barter.session_proposals.select_related("proposed_by", "provider", "learner").annotate(
            has_reviewed=Exists(Review.objects.filter(session_id=OuterRef("pk"), reviewer=request.user)),
        ),
        "current_time": timezone.now(), "time_zone": zone,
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
