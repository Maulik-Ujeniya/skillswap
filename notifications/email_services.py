"""Post-commit transactional mail; no new delivery infrastructure or stored secrets."""
import logging
from datetime import timezone as datetime_timezone
from functools import partial

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.mail import EmailMultiAlternatives
from django.core.validators import validate_email
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse

from accounts.models import EmailVerification
from accounts.identity import friendly_name
from .models import Notification

logger = logging.getLogger(__name__)

EVENTS = {
    Notification.Event.BARTER_RECEIVED: ("New barter request", "You received a new barter request."),
    Notification.Event.BARTER_ACCEPTED: ("Barter request accepted", "Your barter request was accepted."),
    Notification.Event.BARTER_REJECTED: ("Barter request rejected", "Your barter request was rejected."),
    Notification.Event.CHAT_MESSAGE: ("New chat message", "You have a new message in your private barter chat. Sign in to read it."),
    Notification.Event.SESSION_PROPOSED: ("Session proposed", "A new session has been proposed. Review its terms before confirming."),
    Notification.Event.SESSION_CONFIRMED: ("Session confirmed", "Your session proposal was confirmed."),
    Notification.Event.SESSION_DECLINED: ("Session declined", "Your session proposal was declined."),
    Notification.Event.SESSION_SETTLED: ("Session completed and credits settled", "Both participants confirmed completion. The time credits have transferred."),
    "barter_cancelled": ("Barter request cancelled", "The sender cancelled their pending barter request."),
}


def queue_notification_email(notification_id, *, using="default"):
    # Call only for newly created, unique in-app events, inside the business
    # transaction. Rollback discards this callback. Reads/saves never schedule it.
    transaction.on_commit(partial(_deliver_notification, notification_id, using), using=using, robust=True)


def queue_cancellation_email(barter_id, *, using="default"):
    # The locked transition service rejects repeats; do not call from views/saves.
    transaction.on_commit(partial(_deliver_cancellation, barter_id, using), using=using, robust=True)


def eligible_email(user, *, using="default"):
    """Login exemption is not proof of ownership; M25/M26 evidence must match."""
    if not user.is_active:
        return None
    email = user.email.strip()
    try:
        validate_email(email)
        state = user.email_verification
    except (ValidationError, EmailVerification.DoesNotExist):
        return None
    if not state.verified_at or state.email.casefold() != email.casefold():
        return None
    # Legacy duplicates may exist. Do not email private activity to an ambiguous
    # account address, even when one record has verification evidence.
    if get_user_model().objects.using(using).filter(email__iexact=email).exclude(pk=user.pk).exists():
        return None
    return email


def _send(*, recipient_id, event, context, using):
    try:
        user = get_user_model().objects.using(using).select_related("email_verification").filter(pk=recipient_id).first()
        if not user:
            return
        email = eligible_email(user, using=using)
        if not email:
            return
        title, introduction = EVENTS[event]
        body = render_to_string("notifications/email/activity.txt", {
            **context, "username": friendly_name(user), "introduction": introduction,
        })
        message = EmailMultiAlternatives(
            f"SkillSwap: {title}", body, settings.DEFAULT_FROM_EMAIL, [email],
        )
        if message.send() != 1:
            logger.warning("Transactional email was not accepted (event=%s, recipient_id=%s).", event, recipient_id)
    except Exception:
        # SMTP/validation/lookup failures must not undo committed business work.
        # Never log exception text, recipient addresses, bodies or traceback locals.
        logger.warning("Transactional email failed (event=%s, recipient_id=%s).", event, recipient_id)


def _context(barter, path, session=None):
    data = {
        "skill_title": session.skill_title if session else barter.requested_skill.title,
        "action_url": settings.PUBLIC_BASE_URL.rstrip("/") + path,
    }
    if session:
        data.update(
            scheduled_time=session.scheduled_for.astimezone(datetime_timezone.utc).strftime("%d %b %Y at %H:%M UTC"),
            duration_hours=session.duration_hours,
        )
    return data


def _deliver_notification(notification_id, using):
    try:
        item = Notification.objects.using(using).select_related(
            "barter__requested_skill", "session",
        ).filter(pk=notification_id).first()
        if not item or item.event_type not in EVENTS or not item.destination_available:
            return
        context = _context(item.barter, item.expected_destination(), item.session)
        if item.event_type != Notification.Event.SESSION_SETTLED:
            _send(recipient_id=item.recipient_id, event=item.event_type, context=context, using=using)
            return
        session = item.session
        if (not session or not session.settled_at or session.status != "confirmed"
                or not session.provider_completed_at or not session.learner_completed_at
                or {session.provider_id, session.learner_id} != {item.barter.sender_id, item.barter.recipient_id}):
            return
        # Read the committed ledger rather than inventing balances or inferring
        # the payer from who requested the barter or confirmed completion last.
        from credits.models import CreditTransaction
        entries = list(CreditTransaction.objects.using(using).filter(session=session).values_list(
            "wallet__user_id", "kind", "amount",
        ))
        expected = {(session.provider_id, "earned", session.duration_hours),
                    (session.learner_id, "spent", -session.duration_hours)}
        if len(entries) != 2 or set(entries) != expected:
            return
        for user_id, kind, amount in entries:
            _send(recipient_id=user_id, event=item.event_type,
                  context={**context, "credit_kind": kind, "credits": abs(amount),
                           "wallet_url": settings.PUBLIC_BASE_URL.rstrip("/") + reverse("credits:wallet") + "#transaction-history"},
                  using=using)
    except Exception:
        logger.warning("Transactional notification email could not be prepared (notification_id=%s).", notification_id)


def _deliver_cancellation(barter_id, using):
    try:
        from barters.models import BarterRequest
        barter = BarterRequest.objects.using(using).select_related("requested_skill").filter(pk=barter_id).first()
        if not barter or barter.status != BarterRequest.Status.CANCELLED or barter.sender_id == barter.recipient_id:
            return
        context = _context(barter, reverse("barters:my_requests") + f"#barter-{barter.pk}")
        _send(recipient_id=barter.recipient_id, event="barter_cancelled", context=context, using=using)
    except Exception:
        logger.warning("Transactional cancellation email could not be prepared (barter_id=%s).", barter_id)
