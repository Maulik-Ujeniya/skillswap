from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.db import connection, transaction
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .forms import LoginForm, RegistrationForm
from barters.models import BarterRequest, BarterSession
from credits.models import Wallet
from skills.models import SkillListing


@sensitive_post_parameters("password1", "password2")
@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect("accounts:dashboard")
    form = RegistrationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        with transaction.atomic():
            # The built-in User email field is not unique. Serialize public
            # registrations so concurrent requests cannot bypass duplicate checks.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [724901583])
            if form.is_valid():
                form.save()
                messages.success(request, "Your account is ready. Log in to get started.")
                return redirect("accounts:login")
    return render(request, "accounts/register.html", {"form": form})


class UserLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, "Welcome back to SkillSwap.")
        return response


class UserLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        messages.success(request, "You have been logged out.")
        return response


@never_cache
@login_required
def dashboard(request):
    user = request.user
    barter_counts = BarterRequest.objects.filter(Q(sender=user) | Q(recipient=user)).aggregate(
        incoming=Count("pk", filter=Q(recipient=user)),
        incoming_pending=Count("pk", filter=Q(recipient=user, status=BarterRequest.Status.PENDING)),
        outgoing=Count("pk", filter=Q(sender=user)),
        outgoing_pending=Count("pk", filter=Q(sender=user, status=BarterRequest.Status.PENDING)),
    )
    upcoming = BarterSession.objects.filter(
        Q(barter_request__sender=user) | Q(barter_request__recipient=user),
        barter_request__status=BarterRequest.Status.ACCEPTED,
        status=BarterSession.Status.CONFIRMED, scheduled_for__gt=timezone.now(), settled_at__isnull=True,
    )
    return render(request, "accounts/dashboard.html", {
        "skill_count": SkillListing.objects.filter(owner=user).count(),
        "barter_counts": barter_counts,
        "wallet_balance": Wallet.objects.filter(user=user).values_list("balance", flat=True).first(),
        "upcoming_session_count": upcoming.count(),
        "upcoming_sessions": list(upcoming.select_related(
            "barter_request__sender", "barter_request__recipient", "barter_request__requested_skill",
        ).order_by("scheduled_for", "pk")[:3]),
        "time_zone": timezone.get_current_timezone_name(),
        # The existing context processor shares one lazy unread count between
        # the navbar and dashboard; no second notification query is needed.
    })
