from django.core.exceptions import ValidationError
from django.db import transaction

from barters.models import BarterSession
from .eligibility import check_review_eligibility
from .models import Review


@transaction.atomic
def submit_review(*, session_id, reviewer, rating, text=""):
    session = BarterSession.objects.select_for_update().get(pk=session_id)
    recipient_id = check_review_eligibility(session, reviewer)
    if Review.objects.filter(session=session, reviewer=reviewer).exists():
        raise ValidationError("You have already reviewed this session. Submitted reviews cannot be changed.")
    if type(rating) is not int or not 1 <= rating <= 5:
        raise ValidationError("Choose a whole-star rating from 1 to 5.")
    return Review.objects.create(session=session, reviewer=reviewer, recipient_id=recipient_id,
                                 rating=rating, text=text.strip())
