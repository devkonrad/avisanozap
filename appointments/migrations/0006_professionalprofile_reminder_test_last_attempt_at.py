from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("appointments", "0005_alter_whatsappreminder_reminder_type"),
    ]

    operations = [
        migrations.AddField(
            model_name="professionalprofile",
            name="reminder_test_last_attempt_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
