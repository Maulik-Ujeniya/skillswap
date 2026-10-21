from django.conf import settings
from django.db import migrations


def create_existing_profiles(apps, schema_editor):
    user_app, user_model = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(user_app, user_model)
    UserProfile = apps.get_model("accounts", "UserProfile")
    database = schema_editor.connection.alias
    missing_users = User.objects.using(database).exclude(
        pk__in=UserProfile.objects.using(database).values("user_id")
    )
    batch = []
    for user_id in missing_users.values_list("pk", flat=True).iterator(chunk_size=500):
        batch.append(UserProfile(user_id=user_id))
        if len(batch) == 500:
            UserProfile.objects.using(database).bulk_create(batch, ignore_conflicts=True)
            batch = []
    if batch:
        UserProfile.objects.using(database).bulk_create(batch, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [migrations.RunPython(create_existing_profiles, migrations.RunPython.noop)]
