from django.conf import settings
from django.db import migrations, transaction
from django.db.models import F


def grant_existing_users(apps, schema_editor):
    User = apps.get_model(settings.AUTH_USER_MODEL)
    Wallet = apps.get_model("credits", "Wallet")
    Entry = apps.get_model("credits", "CreditTransaction")
    alias = schema_editor.connection.alias
    for user_id in User.objects.using(alias).order_by("pk").values_list("pk", flat=True).iterator():
        with transaction.atomic(using=alias):
            User.objects.using(alias).select_for_update().get(pk=user_id)
            wallet, _ = Wallet.objects.using(alias).get_or_create(user_id=user_id)
            wallet = Wallet.objects.using(alias).select_for_update().get(pk=wallet.pk)
            _, created = Entry.objects.using(alias).get_or_create(
                wallet_id=wallet.pk, kind="welcome",
                defaults={"amount": 5, "description": "Welcome to SkillSwap: 5 credits."},
            )
            if created:
                Wallet.objects.using(alias).filter(pk=wallet.pk).update(balance=F("balance") + 5)


class Migration(migrations.Migration):
    dependencies = [("credits", "0001_initial")]
    # Reapplying is safe; reversing this grant must not claw back spent credits.
    operations = [migrations.RunPython(grant_existing_users, migrations.RunPython.noop)]
