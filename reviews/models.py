from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import F, Q


class ReviewQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if set(kwargs) == {"is_hidden"} and type(kwargs["is_hidden"]) is bool:
            return super().update(**kwargs)
        raise ValidationError("Submitted reviews cannot be edited.")

    def delete(self):
        raise ValidationError("Submitted reviews cannot be deleted.")

    def bulk_update(self, *args, **kwargs):
        raise ValidationError("Submitted reviews cannot be edited.")

    def bulk_create(self, *args, **kwargs):
        raise ValidationError("Submit reviews individually so eligibility can be checked.")


class Review(models.Model):
    # Preserve published reviews if an existing skill/barter deletion removes a session.
    session = models.ForeignKey("barters.BarterSession", on_delete=models.SET_NULL, null=True, blank=True, related_name="reviews")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="written_reviews")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="received_reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    text = models.TextField(blank=True, max_length=2000, validators=[MaxLengthValidator(2000)])
    created_at = models.DateTimeField(auto_now_add=True)
    is_hidden = models.BooleanField(default=False, db_default=False, help_text="Hidden reviews do not contribute to public ratings.")

    objects = ReviewQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["session", "reviewer"], name="one_review_per_session_reviewer"),
            models.CheckConstraint(condition=~Q(reviewer=F("recipient")), name="review_no_self_review"),
            models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name="review_rating_1_to_5"),
        ]

    def clean(self):
        super().clean()
        if self.pk and type(self).objects.filter(pk=self.pk).exists():
            raise ValidationError("Submitted reviews cannot be edited.")
        if not self.session_id:
            raise ValidationError("Choose a completed, settled session.")
        if self.reviewer_id and self.recipient_id:
            from .eligibility import check_review_eligibility
            if self.reviewer_id == self.recipient_id:
                raise ValidationError("You cannot review yourself.")
            if self.session_id and check_review_eligibility(self.session, self.reviewer) != self.recipient_id:
                raise ValidationError("Review only the other participant in this session.")

    def save(self, *args, **kwargs):
        self.full_clean()
        # Insert-only also prevents a manually supplied primary key overwriting a row.
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Submitted reviews cannot be deleted.")
