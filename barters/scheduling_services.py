from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .models import BarterRequest, BarterSession


def check_session_participant(barter, actor):
    if actor.pk not in {barter.sender_id, barter.recipient_id}:
        raise PermissionDenied("Only barter participants can manage sessions.")
    if barter.status != BarterRequest.Status.ACCEPTED:
        raise PermissionDenied("Sessions are available only for accepted barter requests.")


@transaction.atomic
def propose_session(*, request_id, proposer, scheduled_for):
    barter = BarterRequest.objects.select_for_update().get(pk=request_id)
    check_session_participant(barter, proposer)
    proposal = BarterSession(barter_request=barter, proposed_by=proposer, scheduled_for=scheduled_for)
    proposal.full_clean()
    proposal.save()
    return proposal


@transaction.atomic
def respond_to_session(*, session_id, actor, status):
    if status not in {BarterSession.Status.CONFIRMED, BarterSession.Status.DECLINED}:
        raise ValidationError("Choose a valid session response.")
    proposal = BarterSession.objects.select_for_update().get(pk=session_id)
    check_session_participant(proposal.barter_request, actor)
    if proposal.proposed_by_id == actor.pk:
        raise PermissionDenied("Only the other participant can confirm or decline this proposal.")
    if proposal.status != BarterSession.Status.PENDING:
        raise ValidationError("This session proposal has already been answered.")
    proposal.status = status
    proposal.full_clean()
    proposal.save(update_fields=["status", "updated_at"])
    return proposal
