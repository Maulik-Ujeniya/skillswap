from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from barters.models import BarterSession
from .eligibility import check_review_eligibility
from .forms import ReviewForm
from .models import Review
from .services import submit_review


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def create(request, pk):
    session = get_object_or_404(BarterSession.objects.select_related("barter_request", "provider", "learner").filter(
        Q(provider=request.user) | Q(learner=request.user)
    ), pk=pk)
    try:
        recipient_id = check_review_eligibility(session, request.user)
        if Review.objects.filter(session=session, reviewer=request.user).exists():
            raise ValidationError("You have already reviewed this session. Submitted reviews cannot be changed.")
    except ValidationError as error:
        return render(request, "reviews/unavailable.html", {"errors": error.messages, "session": session}, status=409)
    recipient = session.provider if recipient_id == session.provider_id else session.learner
    form = ReviewForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            submit_review(session_id=session.pk, reviewer=request.user, **form.cleaned_data)
        except BarterSession.DoesNotExist as error:
            raise Http404("Session no longer exists.") from error
        except ValidationError as error:
            return render(request, "reviews/unavailable.html", {"errors": error.messages, "session": session}, status=409)
        messages.success(request, "Your review has been published. Submitted reviews cannot be changed.")
        return redirect("reviews:profile", pk=recipient.pk)
    return render(request, "reviews/form.html", {"form": form, "session": session, "recipient": recipient})


@require_GET
def public_profile(request, pk):
    member = get_object_or_404(get_user_model(), pk=pk, is_active=True)
    reviews = Review.objects.filter(recipient=member, is_hidden=False)
    summary = reviews.aggregate(average=Avg("rating"), count=Count("pk"))
    page = Paginator(reviews.select_related("reviewer"), 20).get_page(request.GET.get("page"))
    # Existing profile fields remain private; only usernames and reviews are public.
    return render(request, "reviews/public_profile.html", {"member": member, "summary": summary, "page_obj": page})
