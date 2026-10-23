from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from skills.models import SkillListing

from .forms import BarterRequestForm
from .models import BarterRequest
from .services import create_barter_request, transition_barter_request


@never_cache
@login_required
@require_GET
def my_requests(request):
    requests = BarterRequest.objects.select_related("sender", "recipient", "requested_skill", "offered_skill")
    return render(request, "barters/my_requests.html", {
        "incoming_requests": requests.filter(recipient=request.user),
        "outgoing_requests": requests.filter(sender=request.user),
    })


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def request_create(request, skill_id):
    listing = get_object_or_404(SkillListing.objects.select_related("owner"), pk=skill_id, is_hidden=False)
    if listing.owner_id == request.user.pk:
        raise PermissionDenied("You cannot request your own skill.")
    form = BarterRequestForm(request.POST if request.method == "POST" else None, sender=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            create_barter_request(
                sender=request.user, requested_skill=listing,
                offered_skill=form.cleaned_data["offered_skill"], message=form.cleaned_data["message"],
            )
        except ValidationError as error:
            if hasattr(error, "message_dict"):
                for field, errors in error.message_dict.items():
                    form.add_error(field if field in form.fields else None, errors)
            else:
                form.add_error(None, error)
        else:
            messages.success(request, "Your barter request has been sent.")
            return redirect("barters:my_requests")
    return render(request, "barters/request_form.html", {"form": form, "listing": listing})


@never_cache
@login_required
@require_POST
def request_action(request, pk, action):
    statuses = {"accept": BarterRequest.Status.ACCEPTED, "reject": BarterRequest.Status.REJECTED, "cancel": BarterRequest.Status.CANCELLED}
    try:
        transition_barter_request(request_id=pk, actor=request.user, status=statuses[action])
    except BarterRequest.DoesNotExist as error:
        raise Http404("Barter request not found.") from error
    except ValidationError as error:
        return render(request, "barters/action_error.html", {"errors": error.messages}, status=409)
    messages.success(request, f"Request {statuses[action]}.")
    return redirect("barters:my_requests")
