from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from skills.models import SkillListing


class BarterRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sent_barter_requests"
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="received_barter_requests"
    )
    # Keep every referenced listing and its exchange history; do not cascade or detach.
    requested_skill = models.ForeignKey(
        SkillListing, on_delete=models.PROTECT, related_name="barter_requests"
    )
    offered_skill = models.ForeignKey(
        SkillListing, on_delete=models.PROTECT, null=True, blank=True,
        related_name="offered_barter_requests",
    )
    message = models.TextField(max_length=500, validators=[MaxLengthValidator(500)])
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(condition=~Q(sender=F("recipient")), name="barter_distinct_participants"),
            models.CheckConstraint(
                condition=Q(status__in=["pending", "accepted", "rejected", "cancelled"]),
                name="barter_valid_status",
            ),
            models.UniqueConstraint(
                fields=["sender", "requested_skill"], condition=Q(status="pending"),
                name="barter_unique_pending_request",
                violation_error_message="You already have a pending request for this skill.",
            ),
        ]

    def __str__(self):
        return f"Barter request #{self.pk}: {self.get_status_display()}"

    def clean(self):
        super().clean()
        errors = {}
        if self.sender_id and self.sender_id == self.recipient_id:
            errors["recipient"] = "You cannot request your own skill."
        if self.requested_skill_id:
            owner_id = SkillListing.objects.filter(pk=self.requested_skill_id).values_list("owner_id", flat=True).first()
            if owner_id is not None and owner_id != self.recipient_id:
                errors["requested_skill"] = "The requested skill must belong to the recipient."
        if self.offered_skill_id:
            owner_id = SkillListing.objects.filter(pk=self.offered_skill_id).values_list("owner_id", flat=True).first()
            if owner_id is not None and owner_id != self.sender_id:
                errors["offered_skill"] = "You can only offer a skill that you own."
        if not self.message or not self.message.strip():
            errors["message"] = "Write a short message for the recipient."
        if self._state.adding:
            if self.status != self.Status.PENDING:
                errors["status"] = "New requests must be pending."
        elif self.pk:
            previous = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if previous and previous != self.Status.PENDING and self.status != previous:
                errors["status"] = "A completed request cannot change status."
        if errors:
            raise ValidationError(errors)


class BarterMessage(models.Model):
    barter_request = models.ForeignKey(
        BarterRequest, on_delete=models.CASCADE, related_name="chat_messages"
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="barter_messages"
    )
    content = models.TextField(max_length=2000, validators=[MaxLengthValidator(2000)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return f"Message #{self.pk} on barter request #{self.barter_request_id}"

    def clean(self):
        super().clean()
        errors = {}
        if not self.content or not self.content.strip():
            errors["content"] = "Write a nonempty message."
        if self.barter_request_id:
            barter = BarterRequest.objects.filter(pk=self.barter_request_id).values(
                "sender_id", "recipient_id", "status"
            ).first()
            if barter:
                if self.sender_id not in {barter["sender_id"], barter["recipient_id"]}:
                    errors["sender"] = "Only barter participants can send messages."
                if barter["status"] != BarterRequest.Status.ACCEPTED:
                    errors["barter_request"] = "Chat is available only for accepted barter requests."
        if errors:
            raise ValidationError(errors)


class BarterSession(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        DECLINED = "declined", "Declined"

    barter_request = models.ForeignKey(
        BarterRequest, on_delete=models.CASCADE, related_name="session_proposals"
    )
    proposed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="proposed_barter_sessions"
    )
    scheduled_for = models.DateTimeField()
    # Null terms preserve pre-credit sessions without inventing consent or hours.
    delivered_skill = models.ForeignKey(SkillListing, on_delete=models.PROTECT, null=True, blank=True, related_name="delivery_sessions")
    skill_title = models.CharField(max_length=120, blank=True)
    provider = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="provided_sessions")
    learner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="learning_sessions")
    duration_hours = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(8)])
    provider_completed_at = models.DateTimeField(null=True, blank=True)
    learner_completed_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["pending", "confirmed", "declined"]),
                name="barter_session_valid_status",
            ),
            models.CheckConstraint(condition=Q(duration_hours__isnull=True) | Q(duration_hours__gte=1, duration_hours__lte=8), name="session_duration_1_to_8"),
            models.CheckConstraint(condition=(
                Q(provider__isnull=True, learner__isnull=True, duration_hours__isnull=True)
                | (Q(provider__isnull=False, learner__isnull=False, duration_hours__isnull=False) & ~Q(provider=F("learner")))
            ), name="session_roles_complete_and_distinct"),
            models.CheckConstraint(condition=Q(settled_at__isnull=True) | Q(
                provider_completed_at__isnull=False, learner_completed_at__isnull=False,
                provider__isnull=False, learner__isnull=False, duration_hours__isnull=False, status="confirmed",
            ), name="session_settlement_requires_completion"),
        ]

    def __str__(self):
        return f"Session proposal #{self.pk}: {self.get_status_display()}"

    @property
    def has_credit_terms(self):
        return bool(self.delivered_skill_id and self.provider_id and self.learner_id and self.duration_hours)

    @property
    def ends_at(self):
        return self.scheduled_for + timedelta(hours=self.duration_hours) if self.duration_hours else None

    def clean(self):
        super().clean()
        errors = {}
        previous = None
        if self.pk and not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).values(
                "barter_request_id", "proposed_by_id", "scheduled_for", "status",
                "delivered_skill_id", "skill_title", "provider_id", "learner_id", "duration_hours",
            ).first()
        if self.barter_request_id:
            barter = BarterRequest.objects.filter(pk=self.barter_request_id).values(
                "sender_id", "recipient_id", "status", "requested_skill_id", "offered_skill_id"
            ).first()
            if barter:
                if self.proposed_by_id not in {barter["sender_id"], barter["recipient_id"]}:
                    errors["proposed_by"] = "Only barter participants can propose sessions."
                if barter["status"] != BarterRequest.Status.ACCEPTED:
                    errors["barter_request"] = "Sessions are available only for accepted barter requests."
                if self.delivered_skill_id:
                    expected_provider = None
                    if self.delivered_skill_id == barter["requested_skill_id"]:
                        expected_provider = barter["recipient_id"]
                    elif self.delivered_skill_id == barter["offered_skill_id"]:
                        expected_provider = barter["sender_id"]
                    owner = SkillListing.objects.filter(pk=self.delivered_skill_id).values_list("owner_id", flat=True).first()
                    if expected_provider is None or owner != expected_provider or self.provider_id != expected_provider:
                        errors["delivered_skill"] = "Choose a skill in this barter owned by its provider."
                    participants = {barter["sender_id"], barter["recipient_id"]}
                    if {self.provider_id, self.learner_id} != participants:
                        errors["learner"] = "The other barter participant must be the learner."
        if self._state.adding and not self.has_credit_terms:
            errors["delivered_skill"] = "Choose the skill, provider, learner and duration before proposing a session."
        if previous:
            for field in ["barter_request_id", "proposed_by_id", "scheduled_for", "delivered_skill_id", "skill_title", "provider_id", "learner_id", "duration_hours"]:
                if getattr(self, field) != previous[field]:
                    errors[field.removesuffix("_id")] = "Submitted proposals cannot be edited. Propose a new time instead."
            if previous["status"] != self.Status.PENDING and self.status != previous["status"]:
                errors["status"] = "This session proposal has already been answered."
        elif self.status != self.Status.PENDING:
            errors["status"] = "New session proposals must be pending."
        # Historical sessions remain valid; only new proposals and confirmations
        # require a future time. An expired pending proposal may still be declined.
        if self.scheduled_for:
            if timezone.is_naive(self.scheduled_for):
                errors["scheduled_for"] = "Provide a timezone-aware session date and time."
            elif not previous or (self.status == self.Status.CONFIRMED and previous["status"] != self.Status.CONFIRMED):
                if self.scheduled_for <= timezone.now():
                    errors["scheduled_for"] = "Choose a future session date and time."
        if errors:
            raise ValidationError(errors)
