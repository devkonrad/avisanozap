import logging
from datetime import timedelta

import redis
from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from redis.exceptions import LockNotOwnedError

from appointments.services import send_whatsapp_message
from .models import (
    FreeTrial,
    PROVIDER_MERCADO_PAGO,
    Subscription,
)

logger = logging.getLogger(__name__)

THREE_DAY_WINDOW_START = timedelta(days=3)
THREE_DAY_WINDOW_END = timedelta(days=2)
LAST_DAY_WINDOW = timedelta(days=1)
TRIAL_LOCK_TIMEOUT = 60

MESSAGES = {
    "three_day": (
        "Olá! 👋 Seu período gratuito do AvisanoZap "
        "termina em 3 dias.\n\n"
        "Continue aproveitando todos os recursos da plataforma "
        "contratando um plano antes do vencimento.\n\n"
        "Estamos à disposição para ajudar!"
    ),
    "last_day": (
        "⏰ *Seu período gratuito do AvisanoZap termina amanhã!*\n\n"
        "Aproveite para contratar seu plano e continuar "
        "gerenciando seus agendamentos normalmente.\n\n"
        "Se precisar de ajuda, estamos à disposição!"
    ),
    "expired": (
        "Olá! Seu período gratuito do AvisanoZap chegou ao fim. "
        "O acesso ao painel foi pausado, mas seus dados e agendamentos "
        "continuam guardados.\n\n"
        "Quando quiser voltar, basta contratar um plano. "
        "Não realizamos cobranças automáticas.\n\n"
        "A equipe AvisanoZap permanece à disposição! 💚"
    ),
}

SENT_FIELDS = {
    "three_day": "three_day_reminder_sent_at",
    "last_day": "last_day_reminder_sent_at",
    "expired": "expired_message_sent_at",
}


def _get_notification_type(trial):
    """
    Decide qual notificação deve ser enviada usando o horário atual.
    Deve ser chamado depois da aquisição do lock Redis.
    """
    now = timezone.now()

    if trial.status == FreeTrial.STATUS_CANCELED:
        return None

    if trial.status == FreeTrial.STATUS_ACTIVE:
        if trial.expires_at <= now:
            trial.status = FreeTrial.STATUS_EXPIRED
            trial.save(update_fields=["status", "updated_at"])

        elif (
            trial.expires_at - THREE_DAY_WINDOW_START
            <= now
            < trial.expires_at - THREE_DAY_WINDOW_END
        ):
            return "three_day"

        elif (
            trial.expires_at - LAST_DAY_WINDOW
            <= now
            < trial.expires_at
        ):
            return "last_day"

        else:
            return None

    if trial.status == FreeTrial.STATUS_EXPIRED:
        if trial.expired_message_sent_at:
            return None

        has_active_subscription = Subscription.objects.filter(
            professional=trial.professional,
            provider=PROVIDER_MERCADO_PAGO,
            status=Subscription.STATUS_ACTIVE,
            expires_at__gt=now,
        ).exists()

        if has_active_subscription:
            trial.expired_message_sent_at = now
            trial.save(
                update_fields=["expired_message_sent_at", "updated_at"]
            )
            return None

        return "expired"

    return None


def _send_trial_notification(trial_id):
    redis_client = redis.Redis.from_url(settings.CELERY_BROKER_URL)

    lock = redis_client.lock(
        f"avisanozap:trial-notification:{trial_id}",
        timeout=TRIAL_LOCK_TIMEOUT,
        blocking=False,
    )

    try:
        if not lock.acquire():
            logger.info(
                "Trial %s is already being processed.",
                trial_id,
            )
            return

        try:
            with transaction.atomic():
                try:
                    trial = (
                        FreeTrial.objects
                        .select_related("professional")
                        .get(pk=trial_id)
                    )
                except FreeTrial.DoesNotExist:
                    logger.warning(
                        "Free trial %s not found.",
                        trial_id,
                    )
                    return

                notification_type = _get_notification_type(trial)

                if notification_type is None:
                    return

                sent_field = SENT_FIELDS[notification_type]

                if getattr(trial, sent_field):
                    return

                whatsapp_number = trial.professional.whatsapp_number
                message = MESSAGES[notification_type]

            # A chamada HTTP acontece fora da transação do banco.
            sent = send_whatsapp_message(
                number=whatsapp_number,
                text=message,
            )

            if not sent:
                logger.warning(
                    "Failed to send %s trial notification: %s",
                    notification_type,
                    trial_id,
                )
                return

            with transaction.atomic():
                trial = FreeTrial.objects.select_for_update().get(
                    pk=trial_id,
                )

                if not getattr(trial, sent_field):
                    setattr(trial, sent_field, timezone.now())
                    trial.save(
                        update_fields=[sent_field, "updated_at"]
                    )

        finally:
            try:
                lock.release()
            except LockNotOwnedError:
                logger.warning(
                    "Trial notification lock expired before release: %s",
                    trial_id,
                )

    finally:
        redis_client.close()


@shared_task
def process_free_trial(trial_id):
    _send_trial_notification(trial_id)


@shared_task
def process_free_trials():
    now = timezone.now()
    cutoff = now + THREE_DAY_WINDOW_START

    trial_ids = FreeTrial.objects.filter(
        status=FreeTrial.STATUS_ACTIVE,
        expires_at__lte=cutoff,
    ).values_list("pk", flat=True)

    expired_ids = FreeTrial.objects.filter(
        status=FreeTrial.STATUS_EXPIRED,
        expired_message_sent_at__isnull=True,
    ).values_list("pk", flat=True)

    for trial_id in trial_ids.iterator():
        process_free_trial.delay(str(trial_id))

    for trial_id in expired_ids.iterator():
        process_free_trial.delay(str(trial_id))
