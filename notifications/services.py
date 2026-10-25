from django.core.exceptions import PermissionDenied
from django.db import transaction

from .models import Notification
from .email_services import queue_notification_email
from accounts.identity import friendly_name


@transaction.atomic
def notify_participant(*, actor, barter, event_type, event_id, session=None):
    """Called after successful service writes, inside the same DB transaction."""
    if actor.pk not in {barter.sender_id, barter.recipient_id}:
        raise PermissionDenied("Only barter participants can trigger notifications.")
    recipient_id = barter.recipient_id if actor.pk == barter.sender_id else barter.sender_id
    if recipient_id == actor.pk:
        return None
    descriptions = {
        Notification.Event.BARTER_RECEIVED: "sent you a barter request",
        Notification.Event.BARTER_ACCEPTED: "accepted your barter request",
        Notification.Event.BARTER_REJECTED: "rejected your barter request",
        Notification.Event.CHAT_MESSAGE: "sent you a chat message",
        Notification.Event.SESSION_PROPOSED: "proposed a session",
        Notification.Event.SESSION_CONFIRMED: "confirmed your session proposal",
        Notification.Event.SESSION_DECLINED: "declined your session proposal",
        Notification.Event.SESSION_SETTLED: "confirmed completion; the session is complete and its credits have transferred",
    }
    notification = Notification(recipient_id=recipient_id, event_type=event_type,
        event_key=f"{event_type}:{event_id}", message=f"{friendly_name(actor)} {descriptions[event_type]}.",
        barter=barter, session=session)
    notification.destination = notification.expected_destination()
    # Check content and ownership while letting get_or_create handle repeated delivery.
    notification.full_clean(validate_unique=False, validate_constraints=False)
    result, created = Notification.objects.get_or_create(
        recipient_id=recipient_id, event_key=notification.event_key,
        defaults={"event_type": event_type, "message": notification.message,
                  "destination": notification.destination, "barter": barter, "session": session},
    )
    if created:
        queue_notification_email(result.pk, using=result._state.db)
    return result
