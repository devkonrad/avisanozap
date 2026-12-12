from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("appointments", "0006_professionalprofile_reminder_test_last_attempt_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="whatsappreminder",
            name="last_attempt_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
