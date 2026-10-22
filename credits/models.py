from django.conf import settings
from django.db import models
from django.db.models import Q


class Wallet(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wallet")
    balance = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(balance__gte=0), name="wallet_nonnegative_balance")]


class CreditTransaction(models.Model):
    class Kind(models.TextChoices):
        WELCOME = "welcome", "Welcome credits"
        EARNED = "earned", "Session earnings"
        SPENT = "spent", "Session payment"

    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name="transactions")
    # Keep the ledger if an existing skill/barter deletion removes its sessions.
    session = models.ForeignKey("barters.BarterSession", on_delete=models.SET_NULL, null=True, blank=True, related_name="credit_transactions")
    kind = models.CharField(max_length=7, choices=Kind.choices)
    amount = models.SmallIntegerField()
    description = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["wallet"], condition=Q(kind="welcome"), name="one_welcome_per_wallet"),
            models.UniqueConstraint(fields=["session", "kind"], condition=Q(session__isnull=False), name="one_session_entry_per_kind"),
            models.CheckConstraint(condition=(
                Q(kind="welcome", amount=5, session__isnull=True)
                | Q(kind="earned", amount__gte=1, amount__lte=8)
                | Q(kind="spent", amount__gte=-8, amount__lte=-1)
            ), name="credit_entry_valid_amount"),
        ]
