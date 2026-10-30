"""Bounded, lock-aware retention for expired authentication/email limits."""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import EmailRateLimit


class Command(BaseCommand):
    help = "Delete at most one batch of throttle buckets inactive for 24 hours."

    def add_arguments(self, parser):
        parser.add_argument("--batch-size", type=int, default=1000)

    def handle(self, *args, **options):
        size = options["batch_size"]
        if not 1 <= size <= 10000:
            raise CommandError("Batch size must be between 1 and 10000.")
        cutoff = timezone.now() - timedelta(hours=24)
        with transaction.atomic():
            ids = list(EmailRateLimit.objects.select_for_update(skip_locked=True)
                       .filter(window_start__lte=cutoff)
                       .order_by("window_start", "pk").values_list("pk", flat=True)[:size])
            count, _ = EmailRateLimit.objects.filter(pk__in=ids).delete()
        self.stdout.write(f"Removed {count} expired throttle bucket(s).")
