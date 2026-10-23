from django.core.exceptions import PermissionDenied, ValidationError

from credits.models import CreditTransaction


def check_review_eligibility(session, reviewer):
    barter = session.barter_request
    participants = {session.provider_id, session.learner_id}
    if reviewer.pk not in participants or reviewer.pk not in {barter.sender_id, barter.recipient_id}:
        raise PermissionDenied("Only session participants can review each other.")
    if (len(participants) != 2 or None in participants
            or participants != {barter.sender_id, barter.recipient_id}
            or barter.status != "accepted" or session.status != "confirmed"
            or not session.provider_completed_at or not session.learner_completed_at
            or not session.settled_at or not session.duration_hours):
        raise ValidationError("Reviews are available only after both participants confirm completion and credits successfully transfer.")
    entries = CreditTransaction.objects.filter(session=session)
    if not (entries.filter(kind="spent", wallet__user_id=session.learner_id, amount=-session.duration_hours).exists()
            and entries.filter(kind="earned", wallet__user_id=session.provider_id, amount=session.duration_hours).exists()):
        raise ValidationError("This session has no matching successful credit transfer.")
    return session.learner_id if reviewer.pk == session.provider_id else session.provider_id
