from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from notifications.models import Notification
from notifications.services import notify_participant

from .models import BarterRequest, BarterSession


def check_session_participant(barter, actor):
    if actor.pk not in {barter.sender_id, barter.recipient_id}:
        raise PermissionDenied("Only barter participants can manage sessions.")
    if barter.status != BarterRequest.Status.ACCEPTED:
        raise PermissionDenied("Sessions are available only for accepted barter requests.")


@transaction.atomic
def propose_session(*, request_id, proposer, scheduled_for, delivered_skill, duration_hours):
    barter = BarterRequest.objects.select_for_update().get(pk=request_id)
    check_session_participant(barter, proposer)
    if type(duration_hours) is not int or not 1 <= duration_hours <= 8:
        raise ValidationError("Choose a duration of 1–8 whole hours.")
    provider_id = delivered_skill.owner_id
    learner_id = barter.recipient_id if provider_id == barter.sender_id else barter.sender_id
    proposal = BarterSession(
        barter_request=barter, proposed_by=proposer, scheduled_for=scheduled_for,
        delivered_skill=delivered_skill, skill_title=delivered_skill.title,
        provider_id=provider_id, learner_id=learner_id, duration_hours=duration_hours,
    )
    proposal.full_clean()
    proposal.save()
    notify_participant(actor=proposer, barter=barter, session=proposal,
                       event_type=Notification.Event.SESSION_PROPOSED, event_id=proposal.pk)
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
    event_type = Notification.Event.SESSION_CONFIRMED if status == BarterSession.Status.CONFIRMED else Notification.Event.SESSION_DECLINED
    notify_participant(actor=actor, barter=proposal.barter_request, session=proposal,
                       event_type=event_type, event_id=proposal.pk)
    return proposal
