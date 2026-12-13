
import uuid

from django.contrib.auth.models import User
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class ProfessionalProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    whatsapp_number = models.CharField(max_length=20)
    slug = models.SlugField(
        unique=True,
        help_text="avisanozap.com.br/dra-ana",
    )
    whatsapp_session_status = models.CharField(
        max_length=20,
        default="DISCONNECTED",
    )
    welcome_email_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    reminder_test_last_attempt_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username} ({self.slug})"


class Service(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    professional = models.ForeignKey(
        ProfessionalProfile,
        on_delete=models.CASCADE,
        related_name="services",
    )
    name = models.CharField(max_length=150)
    duration_minutes = models.IntegerField(default=30)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        price = (
            f"{self.price:,.2f}"
            .replace(",", "X")
            .replace(".", ",")
            .replace("X", ".")
        )
        return f"{self.name} - R$ {price}"


class Availability(models.Model):
    DAYS_OF_WEEK = [
        (0, "Segunda-feira"),
        (1, "Terça-feira"),
        (2, "Quarta-feira"),
        (3, "Quinta-feira"),
        (4, "Sexta-feira"),
        (5, "Sábado"),
        (6, "Domingo"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    professional = models.ForeignKey(
        ProfessionalProfile,
        on_delete=models.CASCADE,
        related_name="availabilities",
    )
    day_of_week = models.IntegerField(choices=DAYS_OF_WEEK)
    start_time = models.TimeField()
    end_time = models.TimeField()


class Appointment(models.Model):
    STATUS_PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    STATUS_CONFIRMED = "CONFIRMED"
    STATUS_CANCELED = "CANCELED"
    STATUS_COMPLETED = "COMPLETED"

    STATUS_CHOICES = [
        (STATUS_PENDING_CONFIRMATION, "Aguardando confirmação"),
        (STATUS_CONFIRMED, "Confirmado"),
        (STATUS_CANCELED, "Cancelado"),
        (STATUS_COMPLETED, "Concluído"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    professional = models.ForeignKey(
        ProfessionalProfile,
        on_delete=models.CASCADE,
        related_name="appointments",
    )
    service = models.ForeignKey(Service, on_delete=models.SET_NULL, null=True)
    client_name = models.CharField(max_length=200)
    client_whatsapp = models.CharField(max_length=20)
    start_datetime = models.DateTimeField()
    end_datetime = models.DateTimeField()
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING_CONFIRMATION,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return (
            f"{self.client_name} - "
            f"{self.start_datetime.strftime('%d/%m/%Y %H:%M')}"
        )


class WhatsAppReminder(models.Model):
    REMINDER_TYPES = [
        ("IMMEDIATE", "Confirmação Imediata"),
        ("24H", "Lembrete 24h"),
        ("12H", "Lembrete 12h"),
        ("6H", "Lembrete 6h"),
        ("2H", "Lembrete 2h"),
    ]

    STATUS_CHOICES = [
        ("PENDING", "Pendente"),
        ("SENT", "Enviado"),
        ("FAILED", "Falhou"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.CASCADE,
        related_name="reminders",
    )
    scheduled_for = models.DateTimeField()
    reminder_type = models.CharField(max_length=20, choices=REMINDER_TYPES)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )
    failure_reason = models.CharField(
        max_length=80, blank=True, default="", editable=False,
    )

    @property
    def display_label(self):
        """Rótulo claro do status para o painel do profissional."""
        labels = {
            "PENDING": "Agendado",
            "SENT": "Enviado",
            "FAILED": "Falhou",
        }
        return labels.get(self.status, self.get_status_display())


class ReminderTestConfiguration(models.Model):
    """Configuration for periodic WhatsApp test messages."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enabled = models.BooleanField(
        default=False,
        verbose_name="Teste periódico ativo",
    )
    destination_phone = models.CharField(
        max_length=20,
        blank=True,
        verbose_name="WhatsApp de destino",
        help_text="Número que receberá as mensagens de teste.",
    )
    interval_minutes = models.PositiveIntegerField(
        default=15,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(1440),
        ],
        verbose_name="Intervalo em minutos",
        help_text="Valor entre 1 e 1440 minutos.",
    )
    last_attempt_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Última tentativa",
    )
    last_success_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Último envio bem-sucedido",
    )
    last_result = models.CharField(
        max_length=255,
        blank=True,
        default="Ainda não executado.",
        editable=False,
        verbose_name="Resultado da última tentativa",
    )

    class Meta:
        verbose_name = "Configuração do teste de lembretes"
        verbose_name_plural = "Configuração do teste de lembretes"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        state = "ativo" if self.enabled else "inativo"
        return f"Teste periódico de WhatsApp ({state})"


class WhatsAppConnection(models.Model):
    """Per-business WhatsApp connection (tenant), issue #52.

    Short term provider is an Evolution QR session owned by the
    business; long term it becomes Cloud API Embedded Signup (#53),
    hence the cloud identifiers kept here from day one.
    """

    PROVIDER_EVOLUTION_QR = "evolution_qr"
    PROVIDER_CLOUD_EMBEDDED = "cloud_embedded"
    PROVIDER_CHOICES = [
        (PROVIDER_EVOLUTION_QR, "WhatsApp da empresa via QR"),
        (PROVIDER_CLOUD_EMBEDDED, "WhatsApp oficial (Cloud API)"),
    ]
    STATUS_DISCONNECTED = "DISCONNECTED"
    STATUS_CONNECTING = "CONNECTING"
    STATUS_CONNECTED = "CONNECTED"
    STATUS_ERROR = "ERROR"
    STATUS_CHOICES = [
        (STATUS_DISCONNECTED, "Desconectado"),
        (STATUS_CONNECTING, "Aguardando leitura do QR"),
        (STATUS_CONNECTED, "Conectado"),
        (STATUS_ERROR, "Erro"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    professional = models.OneToOneField(
        ProfessionalProfile, on_delete=models.CASCADE,
        related_name="whatsapp_connection",
    )
    provider = models.CharField(
        max_length=30, choices=PROVIDER_CHOICES,
        default=PROVIDER_EVOLUTION_QR,
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES,
        default=STATUS_DISCONNECTED,
    )
    instance_name = models.CharField(max_length=80, unique=True)
    phone_number = models.CharField(max_length=20, blank=True, default="")
    cloud_waba_id = models.CharField(max_length=64, blank=True, default="")
    cloud_phone_number_id = models.CharField(
        max_length=64, blank=True, default="",
    )
    last_error = models.CharField(max_length=80, blank=True, default="")
    connected_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_connected(self):
        return self.status == self.STATUS_CONNECTED

    @classmethod
    def for_professional(cls, professional):
        connection, _ = cls.objects.get_or_create(
            professional=professional,
            defaults={
                "instance_name": f"avisanozap-{professional.id.hex[:24]}",
            },
        )
        return connection

    def __str__(self):
        return f"{self.professional.slug}: {self.status}"
