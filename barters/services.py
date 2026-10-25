from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from skills.models import SkillListing
from notifications.models import Notification
from notifications.services import notify_participant
from notifications.email_services import queue_cancellation_email

from .models import BarterMessage, BarterRequest


def create_barter_request(*, sender, requested_skill, message, offered_skill=None):
    try:
        with transaction.atomic():
            # Lock in a consistent order to guard ownership/deletion during creation.
            ids = [requested_skill.pk]
            if offered_skill is not None:
                ids.append(offered_skill.pk)
            locked = {
                skill.pk: skill for skill in SkillListing.objects.select_for_update().filter(pk__in=ids).order_by("pk")
            }
            if requested_skill.pk not in locked:
                raise ValidationError("The requested skill no longer exists.")
            requested = locked[requested_skill.pk]
            if requested.is_hidden:
                raise ValidationError("This skill is unavailable for new barter requests.")
            offered = None
            if offered_skill is not None:
                if offered_skill.pk not in locked:
                    raise ValidationError({"offered_skill": "The offered skill no longer exists."})
                offered = locked[offered_skill.pk]
                if offered.is_hidden:
                    raise ValidationError({"offered_skill": "This skill is unavailable for new offers."})
            barter = BarterRequest(
                sender=sender, recipient_id=requested.owner_id, requested_skill=requested,
                offered_skill=offered, message=message.strip(),
            )
            barter.full_clean()
            barter.save()
            notify_participant(actor=sender, barter=barter, event_type=Notification.Event.BARTER_RECEIVED, event_id=barter.pk)
            return barter
    except IntegrityError as error:
        diagnostic = getattr(error.__cause__, "diag", None)
        if getattr(diagnostic, "constraint_name", None) == "barter_unique_pending_request":
            raise ValidationError("You already have a pending request for this skill.") from error
        raise


@transaction.atomic
def transition_barter_request(*, request_id, actor, status):
    if status not in {BarterRequest.Status.ACCEPTED, BarterRequest.Status.REJECTED, BarterRequest.Status.CANCELLED}:
        raise ValidationError("Choose a valid request action.")
    barter = BarterRequest.objects.select_for_update().get(pk=request_id)
    authorized_id = barter.sender_id if status == BarterRequest.Status.CANCELLED else barter.recipient_id
    if actor.pk != authorized_id:
        raise PermissionDenied("You cannot perform this action on this request.")
    if barter.status != BarterRequest.Status.PENDING:
        raise ValidationError("This request is no longer pending and cannot be changed.")
    barter.status = status
    barter.save(update_fields=["status", "updated_at"])
    if status in {BarterRequest.Status.ACCEPTED, BarterRequest.Status.REJECTED}:
        event_type = Notification.Event.BARTER_ACCEPTED if status == BarterRequest.Status.ACCEPTED else Notification.Event.BARTER_REJECTED
        notify_participant(actor=actor, barter=barter, event_type=event_type, event_id=barter.pk)
    elif status == BarterRequest.Status.CANCELLED:
        # Cancellation has no existing in-app event. Keep that behavior intact;
        # only the successful, locked pending -> cancelled transition schedules mail.
        queue_cancellation_email(barter.pk, using=barter._state.db)
    return barter


@transaction.atomic
def send_barter_message(*, request_id, sender, content):
    barter = BarterRequest.objects.select_for_update().get(pk=request_id)
    if sender.pk not in {barter.sender_id, barter.recipient_id}:
        raise PermissionDenied("Only barter participants can access this chat.")
    if barter.status != BarterRequest.Status.ACCEPTED:
        raise PermissionDenied("Chat is available only for accepted barter requests.")
    message = BarterMessage(barter_request=barter, sender=sender, content=content.strip())
    message.full_clean()
    message.save()
    notify_participant(actor=sender, barter=barter, event_type=Notification.Event.CHAT_MESSAGE, event_id=message.pk)
    return message
