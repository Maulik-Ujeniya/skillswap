from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .forms import BarterMessageForm
from .models import BarterRequest
from .services import send_barter_message


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def chat(request, pk):
    barter = get_object_or_404(
        BarterRequest.objects.select_related("sender", "recipient", "requested_skill").filter(
            Q(sender=request.user) | Q(recipient=request.user)
        ), pk=pk,
    )
    if barter.status != BarterRequest.Status.ACCEPTED:
        raise PermissionDenied("Chat is available only for accepted barter requests.")
    form = BarterMessageForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            send_barter_message(request_id=barter.pk, sender=request.user, content=form.cleaned_data["content"])
        except BarterRequest.DoesNotExist as error:
            raise Http404("Barter request not found.") from error
        except ValidationError as error:
            form.add_error("content", error.messages)
        else:
            messages.success(request, "Message sent.")
            return redirect("barters:chat", pk=barter.pk)
    return render(request, "barters/chat.html", {
        "barter": barter, "form": form,
        "chat_messages": barter.chat_messages.select_related("sender"),
    })
