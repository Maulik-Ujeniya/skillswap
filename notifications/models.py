from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse


class Notification(models.Model):
    class Event(models.TextChoices):
        BARTER_RECEIVED = "barter_received", "Barter request received"
        BARTER_ACCEPTED = "barter_accepted", "Barter request accepted"
        BARTER_REJECTED = "barter_rejected", "Barter request rejected"
        CHAT_MESSAGE = "chat_message", "New chat message"
        SESSION_PROPOSED = "session_proposed", "Session proposed"
        SESSION_CONFIRMED = "session_confirmed", "Session confirmed"
        SESSION_DECLINED = "session_declined", "Session declined"
        SESSION_SETTLED = "session_settled", "Session completed and settled"

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    event_type = models.CharField(max_length=32, choices=Event.choices)
    event_key = models.CharField(max_length=100)
    message = models.CharField(max_length=300)
    destination = models.CharField(max_length=200)
    barter = models.ForeignKey("barters.BarterRequest", on_delete=models.SET_NULL, null=True, blank=True, related_name="notifications")
    session = models.ForeignKey("barters.BarterSession", on_delete=models.SET_NULL, null=True, blank=True, related_name="notifications")
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["recipient", "is_read"], name="notification_unread_idx")]
        constraints = [
            models.UniqueConstraint(fields=["recipient", "event_key"], name="notification_one_per_event_recipient"),
            models.CheckConstraint(condition=Q(event_type__in=[
                "barter_received", "barter_accepted", "barter_rejected", "chat_message",
                "session_proposed", "session_confirmed", "session_declined", "session_settled",
            ]), name="notification_valid_event"),
            models.CheckConstraint(condition=(Q(is_read=False, read_at__isnull=True) | Q(is_read=True, read_at__isnull=False)),
                                   name="notification_read_state_consistent"),
        ]

    def expected_destination(self):
        if not self.barter_id:
            return None
        if self.event_type.startswith("barter_"):
            return reverse("barters:my_requests") + f"#barter-{self.barter_id}"
        if self.event_type == self.Event.CHAT_MESSAGE:
            return reverse("barters:chat", args=[self.barter_id])
        if self.event_type.startswith("session_") and self.session_id:
            return reverse("barters:sessions", args=[self.barter_id]) + f"#session-{self.session_id}"
        return None

    @property
    def destination_available(self):
        # Never trust a stored URL or expose a record to someone no longer involved.
        if not self.barter_id or self.destination != self.expected_destination():
            return False
        if self.recipient_id not in {self.barter.sender_id, self.barter.recipient_id}:
            return False
        if self.event_type == self.Event.CHAT_MESSAGE:
            return self.barter.status == "accepted"
        if self.event_type.startswith("session_"):
            return bool(self.session_id and self.session.barter_request_id == self.barter_id and self.barter.status == "accepted")
        return self.event_type in self.Event.values

    def clean(self):
        super().clean()
        if not self.message or not self.message.strip():
            raise ValidationError({"message": "Provide a notification message."})
        if not self.destination_available:
            raise ValidationError({"destination": "Choose an available internal destination belonging to the recipient."})
