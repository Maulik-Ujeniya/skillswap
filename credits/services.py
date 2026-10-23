from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from barters.models import BarterSession
from barters.scheduling_services import check_session_participant
from notifications.models import Notification
from notifications.services import notify_participant
from .models import CreditTransaction, Wallet


def award_welcome_credits(user_id, *, using="default"):
    """Serialize grants and record exactly one opening grant, including on retry."""
    with transaction.atomic(using=using):
        get_user_model().objects.using(using).select_for_update().get(pk=user_id)
        wallet, _ = Wallet.objects.using(using).get_or_create(user_id=user_id)
        wallet = Wallet.objects.using(using).select_for_update().get(pk=wallet.pk)
        _, created = CreditTransaction.objects.using(using).get_or_create(
            wallet=wallet, kind=CreditTransaction.Kind.WELCOME,
            defaults={"amount": 5, "description": "Welcome to SkillSwap: 5 credits."},
        )
        if created:
            wallet.balance += 5
            wallet.save(using=using, update_fields=["balance"])
        return wallet


@transaction.atomic
def confirm_completion(*, session_id, actor):
    # Serialize confirmations, including double-clicks and simultaneous requests.
    session = BarterSession.objects.select_for_update().get(pk=session_id)
    check_session_participant(session.barter_request, actor)
    if not session.has_credit_terms:
        raise ValidationError("This session has no complete credit terms. Agree to a new proposal with a skill and duration.")
    if actor.pk not in {session.provider_id, session.learner_id}:
        raise PermissionDenied("Only this session's provider and learner can confirm completion.")
    if session.status != BarterSession.Status.CONFIRMED:
        raise ValidationError("Both participants must agree to the session first.")
    if timezone.now() < session.ends_at:
        raise ValidationError("Confirm completion only after the scheduled session end time.")
    field = "provider_completed_at" if actor.pk == session.provider_id else "learner_completed_at"
    if session.settled_at or getattr(session, field):
        raise ValidationError("You have already confirmed completion of this session.")
    now = timezone.now()
    setattr(session, field, now)
    if session.provider_completed_at and session.learner_completed_at:
        # Global wallet ordering prevents deadlocks across simultaneous sessions.
        wallets = {wallet.user_id: wallet for wallet in Wallet.objects.select_for_update().filter(
            user_id__in=[session.provider_id, session.learner_id]
        ).order_by("pk")}
        if len(wallets) != 2:
            raise ValidationError("A participant's wallet is missing. Contact the site administrator.")
        learner, provider = wallets[session.learner_id], wallets[session.provider_id]
        hours = session.duration_hours
        if learner.balance < hours:
            # Roll back this confirmation too, allowing a retry after earning credits.
            raise ValidationError("The learner has insufficient credits. No transfer was made; retry this confirmation after they earn enough credits.")
        learner.balance -= hours
        provider.balance += hours
        learner.save(update_fields=["balance"])
        provider.save(update_fields=["balance"])
        CreditTransaction.objects.bulk_create([
            CreditTransaction(wallet=learner, session=session, kind="spent", amount=-hours,
                              description=f"{session.skill_title}: {hours} hour(s), paid to {session.provider.username}."),
            CreditTransaction(wallet=provider, session=session, kind="earned", amount=hours,
                              description=f"{session.skill_title}: {hours} hour(s), earned from {session.learner.username}."),
        ])
        session.settled_at = now
    session.save(update_fields=[field, "settled_at", "updated_at"])
    if session.settled_at:
        notify_participant(actor=actor, barter=session.barter_request, session=session,
                           event_type=Notification.Event.SESSION_SETTLED, event_id=session.pk)
    return session
