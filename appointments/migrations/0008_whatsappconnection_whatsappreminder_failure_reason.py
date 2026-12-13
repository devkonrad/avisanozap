import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("appointments", "0007_whatsappreminder_last_attempt_at")]
    operations = [
        migrations.AddField(
            model_name="whatsappreminder", name="failure_reason",
            field=models.CharField(blank=True, default="", editable=False, max_length=80),
        ),
        migrations.CreateModel(
            name="WhatsAppConnection",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("provider", models.CharField(choices=[("evolution_qr", "WhatsApp da empresa via QR"), ("cloud_embedded", "WhatsApp oficial (Cloud API)")], default="evolution_qr", max_length=30)),
                ("status", models.CharField(choices=[("DISCONNECTED", "Desconectado"), ("CONNECTING", "Aguardando leitura do QR"), ("CONNECTED", "Conectado"), ("ERROR", "Erro")], default="DISCONNECTED", max_length=20)),
                ("instance_name", models.CharField(max_length=80, unique=True)),
                ("phone_number", models.CharField(blank=True, default="", max_length=20)),
                ("cloud_waba_id", models.CharField(blank=True, default="", max_length=64)),
                ("cloud_phone_number_id", models.CharField(blank=True, default="", max_length=64)),
                ("last_error", models.CharField(blank=True, default="", max_length=80)),
                ("connected_at", models.DateTimeField(blank=True, null=True)),
                ("last_checked_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("professional", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="whatsapp_connection", to="appointments.professionalprofile")),
            ],
        ),
    ]
