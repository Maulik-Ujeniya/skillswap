from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.db.models import F, Q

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
    requested_skill = models.ForeignKey(
        SkillListing, on_delete=models.CASCADE, related_name="barter_requests"
    )
    offered_skill = models.ForeignKey(
        SkillListing, on_delete=models.SET_NULL, null=True, blank=True,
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
