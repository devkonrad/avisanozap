import logging
import re
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

logger = logging.getLogger(__name__)

PUBLIC_BASE_URL = "https://www.avisanozap.com.br"


def build_reminder_message(*, client_name, service_name, professional_name, start_datetime, professional_whatsapp=""):
    """Build the exact WhatsApp reminder text sent to clients.

    Single source of truth for the scheduled reminder, the dashboard
    preview and the onboarding test message, so they never diverge.
    """
    date_formatted = timezone.localtime(start_datetime).strftime(
        "%d/%m/%Y às %H:%M"
    )
    digits = "".join(ch for ch in (professional_whatsapp or "") if ch.isdigit())
    if digits:
        if not digits.startswith("55"):
            digits = f"55{digits}"
        contact_message = (
            f"Entre em contato com o profissional "
            f"*{professional_name}* pelo WhatsApp:\n"
            f"https://wa.me/{digits}"
        )
    else:
        contact_message = (
            "Para reagendar ou desmarcar, entre em contato "
            f"diretamente com o profissional *{professional_name}*."
        )
    return (
        f"Olá, {client_name}! 👋\n\n"
        f"Passando para lembrar do seu agendamento de "
        f"*{service_name}* para *{date_formatted}*.\n\n"
        f"{contact_message}"
    )


def normalize_brazilian_phone(number: str) -> str:
    """Normalize a Brazilian mobile number to the full WhatsApp format."""
    digits = re.sub(r"\D", "", number)

    if digits.startswith("55") and len(digits) in (12, 13):
        digits = digits[2:]

    if len(digits) not in (10, 11):
        raise ValueError("Invalid Brazilian phone number.")

    area_code = int(digits[:2])
    subscriber = digits[2:]

    if not 11 <= area_code <= 99:
        raise ValueError("Invalid Brazilian area code.")

    if len(subscriber) == 8:
        subscriber = f"9{subscriber}"
    elif len(subscriber) == 9 and subscriber[0] != "9":
        raise ValueError("Invalid Brazilian mobile number.")

    return f"55{digits[:2]}{subscriber}"


def _masked_phone(number):
    return f"***{number[-4:]}" if len(number) >= 4 else "***"


def get_evolution_connection_state():
    """Return (ok, detail) for the configured Evolution instance.

    Detail is safe to log/show: it never includes the API key.
    """
    url = (
        f'{settings.EVOLUTION_API_URL.rstrip("/")}'
        f'/instance/connectionState/{settings.EVOLUTION_INSTANCE_NAME}'
    )
    try:
        response = requests.get(
            url,
            headers={"apikey": settings.EVOLUTION_API_KEY},
            timeout=10,
        )
    except requests.RequestException as exc:
        return False, f"Evolution unreachable: {type(exc).__name__}"

    if not response.ok:
        return False, f"Evolution connectionState HTTP {response.status_code}"

    try:
        payload = response.json()
    except ValueError:
        return False, "Evolution connectionState returned invalid JSON"

    instance = payload.get("instance", payload) if isinstance(payload, dict) else {}
    state = instance.get("state") or instance.get("connectionStatus") or "unknown"
    return state in {"open", "connected"}, f"Evolution instance state: {state}"


def send_whatsapp_message_with_result(number: str, text: str):
    """Send text and return (sent, safe_failure_reason)."""
    try:
        number = normalize_brazilian_phone(number)
    except (ValueError, TypeError):
        logger.exception("Invalid WhatsApp number.")
        return False, "invalid_phone"

    url = (
        f'{settings.EVOLUTION_API_URL.rstrip("/")}'
        f'/message/sendText/{settings.EVOLUTION_INSTANCE_NAME}'
    )
    headers = {
        "apikey": settings.EVOLUTION_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"number": number, "text": text}

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=10)
    except requests.RequestException as exc:
        logger.exception(
            "Evolution API request failed for number %s.",
            _masked_phone(number),
        )
        return False, f"evolution_unreachable:{type(exc).__name__}"

    if not response.ok:
        # Response bodies can contain provider details; keep only status
        # in persistent storage/logs to avoid leaking sensitive data.
        logger.error(
            "Evolution API returned HTTP %s for number %s.",
            response.status_code,
            _masked_phone(number),
        )
        return False, f"evolution_http_{response.status_code}"

    logger.info("WhatsApp message sent successfully to %s.", _masked_phone(number))
    return True, ""


def send_whatsapp_message(number: str, text: str) -> bool:
    """Send a text message through the Evolution API."""
    sent, _ = send_whatsapp_message_with_result(number, text)
    return sent

def send_whatsapp_poll(
    number: str,
    question: str,
    options: list[str],
) -> bool:
    """Send a single-choice poll through the Evolution API."""
    try:
        number = normalize_brazilian_phone(number)
    except (ValueError, TypeError):
        logger.exception("Invalid WhatsApp number for poll.")
        return False

    url = (
        f'{settings.EVOLUTION_API_URL.rstrip("/")}'
        f'/message/sendPoll/{settings.EVOLUTION_INSTANCE_NAME}'
    )
    headers = {
        "apikey": settings.EVOLUTION_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "number": number,
        "name": question,
        "selectableCount": 1,
        "values": options,
    }

    try:
        response = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=10,
        )
    except requests.RequestException:
        logger.exception(
            "Evolution API poll request failed for number %s.",
            number,
        )
        return False

    if not response.ok:
        logger.error(
            "Evolution API returned HTTP %s when sending poll to %s: %s",
            response.status_code,
            number,
            response.text[:1000],
        )
        return False

    logger.info("WhatsApp poll sent successfully to %s.", number)
    return True


def send_signup_continuation_message(subscription_id) -> bool:
    """Send the signup continuation link for an active subscription."""
    from billing.models import Subscription

    try:
        subscription = Subscription.objects.get(pk=subscription_id)
    except Subscription.DoesNotExist:
        logger.error(
            "Cannot send signup link: subscription %s does not exist.",
            subscription_id,
        )
        return False

    if subscription.status != Subscription.STATUS_ACTIVE:
        logger.warning(
            "Cannot send signup link for inactive subscription %s.",
            subscription_id,
        )
        return False

    if subscription.professional_id:
        logger.info(
            "Signup already completed for subscription %s.",
            subscription_id,
        )
        return False

    if not subscription.customer_whatsapp:
        logger.error(
            "Cannot send signup link: subscription %s has no WhatsApp number.",
            subscription_id,
        )
        return False

    query_string = urlencode({"subscription": str(subscription.pk)})
    signup_url = (
        f"{PUBLIC_BASE_URL}{reverse('accounts:signup')}?"
        f"{query_string}"
    )

    message = (
        "Olá! Seu pagamento foi confirmado e seu acesso ao AvisanoZap "
        "está ativo.\n\n"
        "Para concluir seu cadastro e começar a usar a plataforma, "
        "acesse o link abaixo:\n"
        f"{signup_url}\n\n"
        "Use o mesmo e-mail informado na compra."
    )

    return send_whatsapp_message(
        subscription.customer_whatsapp,
        message,
    )
