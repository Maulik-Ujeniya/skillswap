from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .services import award_welcome_credits


@receiver(post_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="credits.welcome_grant")
def welcome_grant(sender, instance, created, raw, using, **kwargs):
    if created and not raw:
        award_welcome_credits(instance.pk, using=using)
