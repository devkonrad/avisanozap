from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("appointments", "0007_whatsappreminder_last_attempt_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="whatsappreminder",
            name="failure_reason",
            field=models.CharField(
                blank=True,
                editable=False,
                max_length=500,
            ),
        ),
    ]
