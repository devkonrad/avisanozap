import json
import logging
import re
import secrets
from datetime import datetime, timedelta
import math

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from prospects.services import process_prospect_reply

from .forms import (
    ProfessionalProfileUpdateForm,
    ServiceForm,
    DashboardAppointmentForm,
)
from .models import (
    Appointment,
    ProfessionalProfile,
    Service,
    WhatsAppConnection,
    WhatsAppReminder,
)
from .services import (
    build_reminder_message,
    normalize_brazilian_phone,
    send_whatsapp_message,
)
from .tasks import send_appointment_notifications
from billing.decorators import professional_access_required

logger = logging.getLogger(__name__)

def _dashboard_activation_context(request, profile):
    """Dados de ativação: link público, trial e checklist (estado real)."""
    from billing.models import FreeTrial

    public_url = request.build_absolute_uri(
        reverse("public_schedule", kwargs={"slug": profile.slug})
    )
    # Link compartilhado nunca pode sair http:// em produção, mesmo
    # se o proxy não repassar o X-Forwarded-Proto.
    if not settings.DEBUG and public_url.startswith("http://"):
        public_url = "https://" + public_url[len("http://"):]
    has_service = profile.services.exists()
    whatsapp_connection = WhatsAppConnection.objects.filter(
        professional=profile
    ).first()
    whatsapp_connected = bool(
        whatsapp_connection and whatsapp_connection.is_connected
    )
    has_appointment = Appointment.objects.filter(
        professional=profile
    ).exists()

    trial_days_remaining = None
    trial = (
        FreeTrial.objects.filter(
            professional=profile,
            status=FreeTrial.STATUS_ACTIVE,
            expires_at__gt=timezone.now(),
        )
        .order_by("-expires_at")
        .first()
    )
    if trial:
        remaining = trial.expires_at - timezone.now()
        trial_days_remaining = max(
            0, math.ceil(remaining.total_seconds() / 86400)
        )

    professional_name = (
        profile.user.get_full_name().strip()
        or profile.user.username
    )
    first_service = profile.services.order_by("name").first()
    reminder_preview = build_reminder_message(
        client_name="Maria",
        service_name=(
            first_service.name if first_service else "Corte de cabelo"
        ),
        professional_name=professional_name,
        start_datetime=timezone.now() + timedelta(days=1),
        professional_whatsapp=profile.whatsapp_number,
    )

    return {
        "reminder_preview": reminder_preview,
        "public_schedule_url": public_url,
        "trial_days_remaining": trial_days_remaining,
        "onboarding_steps": [
            {
                "label": "Crie seu primeiro serviço",
                "done": has_service,
                "url_name": "service_create",
                "action": "Criar serviço",
            },
            {
                "label": "Copie e compartilhe seu link de agendamento",
                "done": has_service,
                "url_name": None,
                "action": "Copiar link",
            },
            {
                "label": "Conecte o WhatsApp da sua empresa",
                "done": whatsapp_connected,
                "url_name": "whatsapp_connection",
                "action": "Conectar WhatsApp",
            },
            {
                "label": "Crie um agendamento de teste",
                "done": has_appointment,
                "url_name": "appointment_create",
                "action": "Novo agendamento",
            },
        ],
        "onboarding_complete": (
            has_service and has_appointment and whatsapp_connected
        ),
        "whatsapp_connected": whatsapp_connected,
        "whatsapp_connection_status": (
            whatsapp_connection.status if whatsapp_connection else "DISCONNECTED"
        ),
    }

REMINDER_TEST_COOLDOWN = timedelta(minutes=5)


@login_required
@professional_access_required
@require_POST
def send_test_reminder_view(request):
    """Send a real reminder test to the professional's own WhatsApp."""
    now = timezone.now()
    with transaction.atomic():
        profile = get_object_or_404(
            ProfessionalProfile.objects.select_for_update().select_related(
                "user"
            ),
            user=request.user,
        )
        last_attempt = profile.reminder_test_last_attempt_at
        if last_attempt and now - last_attempt < REMINDER_TEST_COOLDOWN:
            wait_seconds = int(
                (REMINDER_TEST_COOLDOWN - (now - last_attempt))
                .total_seconds()
            )
            wait_minutes = max(1, math.ceil(wait_seconds / 60))
            messages.warning(
                request,
                "Você já pediu um teste há pouco. "
                f"Aguarde cerca de {wait_minutes} minuto(s) "
                "para testar de novo.",
            )
            return redirect("appointments_dashboard")
        if not profile.whatsapp_number:
            messages.error(
                request,
                "Cadastre seu WhatsApp em Meus dados para receber "
                "o teste de lembrete.",
            )
            return redirect("professional_profile")
        profile.reminder_test_last_attempt_at = now
        profile.save(update_fields=["reminder_test_last_attempt_at"])
        professional_name = (
            profile.user.get_full_name().strip()
            or profile.user.username
        )
        first_service = profile.services.order_by("name").first()
        whatsapp_number = profile.whatsapp_number
        preview = build_reminder_message(
            client_name="Maria",
            service_name=(
                first_service.name
                if first_service
                else "Corte de cabelo"
            ),
            professional_name=professional_name,
            start_datetime=now + timedelta(days=1),
            professional_whatsapp=whatsapp_number,
        )

    text = (
        "🧪 *Teste do AvisanoZap*\n"
        "É assim que seu cliente recebe o lembrete:\n\n"
        f"{preview}"
    )
    try:
        sent = send_whatsapp_message(
            number=whatsapp_number, text=text, professional=profile
        )
    except Exception:
        logger.exception(
            "Unexpected error sending reminder test for profile %s.",
            profile.id,
        )
        sent = False
    if sent:
        messages.success(
            request,
            "Teste enviado! Confira seu WhatsApp: é assim que "
            "seu cliente recebe o lembrete.",
        )
    else:
        messages.error(
            request,
            "Não conseguimos enviar o teste agora. Conecte o "
            "WhatsApp da sua empresa no painel e tente de novo.",
        )
    return redirect("appointments_dashboard")


def public_schedule_view(request, slug):
    """Display the public scheduling page for a professional."""
    profile = get_object_or_404(
        ProfessionalProfile.objects.select_related("user"),
        slug=slug,
    )
    services = profile.services.filter(is_active=True)

    professional_name = (
        profile.user.get_full_name().strip()
        or profile.user.username
    )

    service_names = list(
        services.values_list("name", flat=True)[:5]
    )

    description = (
        f"Agende seu horário com {professional_name} online. "
    )

    if service_names:
        description += (
            f"Confira serviços como {', '.join(service_names)} "
            "e escolha o melhor horário."
        )
    else:
        description += (
            "Consulte os serviços disponíveis e solicite seu horário."
        )

    context = {
        "profile_name": professional_name,
        "profile": profile,
        "services": services,
        "seo_title": f"Agende com {professional_name} | AvisanoZap",
        "seo_description": description,
        "seo_canonical": request.build_absolute_uri(),
    }

    return render(
        request,
        "appointments/public_schedule.html",
        context,
    )


@professional_access_required
@login_required
def appointments_dashboard_view(request):
    """Display and filter appointments for the logged-in professional."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    appointments = (
        Appointment.objects.filter(professional=profile)
        .select_related("service")
        .prefetch_related(
            Prefetch(
                "reminders",
                queryset=WhatsAppReminder.objects.order_by(
                    "scheduled_for"
                ),
            )
        )
        .order_by("-start_datetime", "-id")
    )

    client_name = request.GET.get("client_name", "").strip()
    date_from = request.GET.get("date_from", "").strip()
    date_to = request.GET.get("date_to", "").strip()

    if client_name:
        appointments = appointments.filter(
            client_name__icontains=client_name,
        )

    def _parse_filter_date(value):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    parsed_from = _parse_filter_date(date_from)
    parsed_to = _parse_filter_date(date_to)
    # O seletor nativo (type=date) só aceita valor ISO no value.
    date_from = parsed_from.isoformat() if parsed_from else ""
    date_to = parsed_to.isoformat() if parsed_to else ""
    if parsed_from:
        appointments = appointments.filter(
            start_datetime__date__gte=parsed_from,
        )
    if parsed_to:
        appointments = appointments.filter(
            start_datetime__date__lte=parsed_to,
        )

    paginator = Paginator(appointments, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    profile = request.user.profile

    context = {
        "page_obj": page_obj,
        "client_name": client_name,
        "date_from": date_from,
        "date_to": date_to,
        "profile": profile,
        **_dashboard_activation_context(request, profile),
    }

    return render(
        request,
        "appointments/dashboard.html",
        context,
    )


@professional_access_required
@login_required
def services_dashboard_view(request):
    """List services belonging to the logged-in professional."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    services = profile.services.order_by("name")

    return render(
        request,
        "appointments/services.html",
        {
            "profile": profile,
            "services": services,
        },
    )


@professional_access_required
@login_required
def service_create_view(request):
    """Create a service for the logged-in professional."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    if request.method == "POST":
        form = ServiceForm(request.POST)

        if form.is_valid():
            service = form.save(commit=False)
            service.professional = profile
            service.save()

            return redirect("services_dashboard")
    else:
        form = ServiceForm()

    return render(
        request,
        "appointments/service_form.html",
        {
            "form": form,
            "profile": profile,
            "page_title": "Novo serviço",
        },
    )


@professional_access_required
@login_required
def service_edit_view(request, service_id):
    """Edit a service belonging to the logged-in professional."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    service = get_object_or_404(
        Service,
        id=service_id,
        professional=profile,
    )

    if request.method == "POST":
        form = ServiceForm(request.POST, instance=service)

        if form.is_valid():
            form.save()
            return redirect("services_dashboard")
    else:
        form = ServiceForm(instance=service)

    return render(
        request,
        "appointments/service_form.html",
        {
            "form": form,
            "profile": profile,
            "service": service,
            "page_title": "Editar serviço",
        },
    )


@login_required
@professional_access_required
@require_POST
def cancel_appointment_view(request, appointment_id):
    """Cancel a confirmed appointment and notify the client."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    with transaction.atomic():
        appointment = get_object_or_404(
            Appointment.objects.select_for_update(
                of=("self",),
            ).select_related(
                "service",
                "professional",
                "professional__user",
            ),
            id=appointment_id,
            professional=profile,
        )

        if appointment.status != Appointment.STATUS_CONFIRMED:
            return redirect("appointments_dashboard")

        appointment.status = Appointment.STATUS_CANCELED
        appointment.save(update_fields=["status"])

        WhatsAppReminder.objects.filter(
            appointment=appointment,
            status="PENDING",
        ).update(status="FAILED")

        client_name = appointment.client_name
        client_whatsapp = appointment.client_whatsapp
        professional_name = (
            appointment.professional.user.get_full_name()
            or appointment.professional.user.username
        )

    message = (
        f"Olá, {client_name}! 😊\n\n"
        f"Infelizmente, {professional_name} precisou cancelar "
        "seu atendimento por motivos de força maior.\n\n"
        "Pedimos desculpas pelo inconveniente.\n\n"
        "Por favor, entre em contato para obter mais informações "
        "e combinar um novo horário.\n\n"
        "Agradecemos a compreensão! 💚\n"
        "AvisanoZap"
    )

    try:
        sent = send_whatsapp_message(
            number=client_whatsapp,
            text=message,
            professional=profile,
        )
    except Exception:
        logger.exception(
            "Unexpected error sending cancellation notification "
            "for appointment %s.",
            appointment_id,
        )
    else:
        if not sent:
            logger.error(
                "Cancellation notification failed for appointment %s.",
                appointment_id,
            )

    return redirect("appointments_dashboard")


@professional_access_required
@login_required
def professional_profile_view(request):
    """Display and update the logged-in professional's profile."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )

    if request.method == "POST":
        form = ProfessionalProfileUpdateForm(
            request.POST,
            user=request.user,
            profile=profile,
        )

        if form.is_valid():
            form.save()
            return redirect("professional_profile")
    else:
        form = ProfessionalProfileUpdateForm(
            user=request.user,
            profile=profile,
        )

    return render(
        request,
        "appointments/profile.html",
        {
            "form": form,
            "profile": profile,
            **_dashboard_activation_context(request, profile),
        },
    )


@csrf_exempt
@require_POST
def evolution_webhook_view(request):
    """Process appointment and prospect replies from Evolution API."""
    expected_token = settings.EVOLUTION_WEBHOOK_TOKEN
    provided_token = request.headers.get("X-Webhook-Token", "")

    if not secrets.compare_digest(provided_token, expected_token):
        return JsonResponse(
            {"detail": "Invalid webhook token."},
            status=401,
        )

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"detail": "Invalid JSON payload."},
            status=400,
        )

    if not isinstance(payload, dict):
        return JsonResponse(
            {"detail": "Expected a JSON object."},
            status=400,
        )

    event = payload.get("event")
    if not isinstance(event, str) or event.lower() != "messages.upsert":
        return JsonResponse({"received": True})

    data = payload.get("data")
    if not isinstance(data, dict):
        return JsonResponse({"received": True})

    key = data.get("key")
    message = data.get("message")

    if not isinstance(key, dict) or not isinstance(message, dict):
        return JsonResponse({"received": True})

    # Ignore messages sent by the connected business itself.
    # Replying SIM from the business's own number (self-chat test)
    # arrives as fromMe and must not confirm anything: only a reply
    # from the client's number (fromMe=False) confirms/cancels.
    if key.get("fromMe") is True:
        logger.info(
            "Ignoring fromMe webhook: own-number messages do not "
            "confirm appointments."
        )
        return JsonResponse({"received": True})

    phone = None

    # Try the alternate JID first because remoteJid may contain a LID.
    for jid in (key.get("remoteJidAlt"), key.get("remoteJid")):
        if not isinstance(jid, str):
            continue

        raw_phone = jid.split("@", 1)[0].split(":", 1)[0]

        try:
            phone = normalize_brazilian_phone(raw_phone)
            break
        except ValueError:
            continue

    if phone is None:
        logger.warning(
            "Ignoring webhook with an invalid Brazilian phone number."
        )
        return JsonResponse({"received": True})

    text = message.get("conversation", "")

    if not text:
        extended_text = message.get("extendedTextMessage", {})
        if isinstance(extended_text, dict):
            text = extended_text.get("text", "")

    if not isinstance(text, str) or not text.strip():
        return JsonResponse({"received": True})

    # Accept "Sim!", "sim." etc., not only the bare word.
    answer = re.sub(r"[^A-ZÀ-ÖØ-Þ]", "", text.strip().upper())
    provider_message_id = key.get("id", "")
    if not isinstance(provider_message_id, str):
        provider_message_id = ""

    legacy_phone = (
        f"{phone[:4]}{phone[5:]}"
        if len(phone) == 13
        else phone
    )
    # client_whatsapp may be stored normalized (55+DDD+9+number),
    # without the ninth digit, or without the country code in
    # older/manual records. Match every equivalent format.
    phone_candidates = {
        phone,
        legacy_phone,
        phone[2:],
        legacy_phone[2:],
    }

    # Route by tenant instance: a reply on one business's WhatsApp
    # must never touch another business's appointments.
    instance_name = payload.get("instance")
    tenant_professional = None
    if isinstance(instance_name, str) and instance_name:
        connection = WhatsAppConnection.objects.filter(
            instance_name=instance_name
        ).select_related("professional").first()
        if connection is not None:
            tenant_professional = connection.professional
        elif instance_name != settings.EVOLUTION_INSTANCE_NAME:
            logger.warning("Webhook from unknown instance ignored.")
            return JsonResponse({"received": True})

    # Appointment replies take priority over prospect replies.
    if answer in {"SIM", "NÃO", "NAO"}:
        with transaction.atomic():
            appointments = list(
                Appointment.objects.select_for_update(
                    of=("self",),
                )
                .filter(
                    client_whatsapp__in=phone_candidates,
                    status=Appointment.STATUS_PENDING_CONFIRMATION,
                )
                .select_related("service", "professional")
                .order_by("-created_at", "-id")
            )
            if tenant_professional is not None:
                appointments = [
                    item for item in appointments
                    if item.professional_id == tenant_professional.id
                ]

            if appointments:
                if answer != "SIM" and len(appointments) > 1:
                    logger.info(
                        "Cancellation reply not processed: found %s "
                        "pending appointments for phone %s.",
                        len(appointments),
                        phone,
                    )
                    return JsonResponse({"received": True})

                appointment = appointments[0]
                confirmed = answer == "SIM"

                if confirmed and len(appointments) > 1:
                    other_ids = [
                        item.id for item in appointments[1:]
                    ]

                    deleted_count, _ = Appointment.objects.filter(
                        id__in=other_ids,
                        status=Appointment.STATUS_PENDING_CONFIRMATION,
                    ).delete()

                    logger.info(
                        "Deleted %s duplicate pending appointments "
                        "for phone %s.",
                        deleted_count,
                        phone,
                    )

                appointment.status = (
                    Appointment.STATUS_CONFIRMED
                    if confirmed
                    else Appointment.STATUS_CANCELED
                )
                appointment.save(update_fields=["status"])
            else:
                logger.info(
                    "No pending appointment matched %s reply from "
                    "phone ending %s (instance=%s).",
                    answer,
                    phone[-4:],
                    instance_name,
                )
                appointment = None

        if appointment is not None:
            if confirmed:
                service_name = (
                    appointment.service.name
                    if appointment.service
                    else "Serviço não informado"
                )

                professional = appointment.professional
                professional_name = (
                    getattr(professional, "name", None)
                    or getattr(professional, "slug", None)
                    or "PROFISSIONAL"
                ).replace("-", "").upper()

                date_formatted = timezone.localtime(
                    appointment.start_datetime
                ).strftime("%d/%m/%Y às %H:%M")

                notifications = [
                    (
                        appointment.client_whatsapp,
                        (
                            f"Olá, {appointment.client_name}! 😊\n\n"
                            f"Seu agendamento de *{service_name}* com "
                            f"*{professional_name}* está confirmado para "
                            f"*{date_formatted}*.\n\n"
                            "Obrigado por usar o AvisanoZap!"
                        ),
                    ),
                ]

                if professional.whatsapp_number:
                    notifications.append(
                        (
                            professional.whatsapp_number,
                            (
                                "✅ *Agendamento confirmado!*\n\n"
                                f"O cliente *{appointment.client_name}* "
                                f"confirmou o agendamento de "
                                f"*{service_name}* para "
                                f"*{date_formatted}*."
                            ),
                        )
                    )

                for number, notification in notifications:
                    try:
                        sent = send_whatsapp_message(
                            number=number,
                            text=notification,
                            professional=professional,
                        )
                    except Exception:
                        logger.exception(
                            "Unexpected error sending confirmation "
                            "notification for appointment %s.",
                            appointment.id,
                        )
                        continue

                    if not sent:
                        logger.error(
                            "Failed to send confirmation notification "
                            "for appointment %s.",
                            appointment.id,
                        )

            logger.info(
                "Appointment %s status updated to %s.",
                appointment.id,
                appointment.status,
            )
            return JsonResponse({"received": True})

    if tenant_professional is not None:
        return JsonResponse({"received": True})

    # No pending appointment consumed this reply. Check prospects.
    try:
        result = process_prospect_reply(
            phone=phone,
            message=text.strip(),
            provider_message_id=provider_message_id,
        )
    except Exception:
        logger.exception(
            "Unexpected error processing prospect reply from %s.",
            phone,
        )
        return JsonResponse(
            {"detail": "Error processing prospect reply."},
            status=500,
        )

    logger.info(
        "Prospect reply from %s processed with result: %s.",
        phone,
        result,
    )

    return JsonResponse({"received": True})


@professional_access_required
@login_required
def appointment_create_view(request):
    """Create an appointment from the professional dashboard."""
    profile = get_object_or_404(
        ProfessionalProfile,
        user=request.user,
    )
    services = profile.services.all().order_by("name")

    if not services.exists():
        return render(
            request,
            "appointments/appointment_form.html",
            {
                "profile": profile,
                "services": services,
                "form": None,
            },
        )

    if request.method == "POST":
        form = DashboardAppointmentForm(
            request.POST,
            professional=profile,
        )

        if form.is_valid():
            appointment = form.save(commit=False)
            appointment.professional = profile
            appointment.end_datetime = (
                appointment.start_datetime
                + timedelta(
                    minutes=appointment.service.duration_minutes,
                )
            )
            appointment.status = (
                Appointment.STATUS_PENDING_CONFIRMATION
            )

            with transaction.atomic():
                appointment.save()

                now = timezone.now()
                reminder_intervals = (
                    ("24H", 24),
                    ("12H", 12),
                    ("6H", 6),
                )

                for reminder_type, hours_before in reminder_intervals:
                    reminder_time = (
                        appointment.start_datetime
                        - timedelta(hours=hours_before)
                    )

                    if reminder_time > now:
                        WhatsAppReminder.objects.create(
                            appointment=appointment,
                            scheduled_for=reminder_time,
                            reminder_type=reminder_type,
                            status="PENDING",
                        )

                transaction.on_commit(
                    lambda: send_appointment_notifications.delay(
                        str(appointment.id),
                    )
                )

            return redirect("appointments_dashboard")
    else:
        form = DashboardAppointmentForm(
            professional=profile,
        )

    return render(
        request,
        "appointments/appointment_form.html",
        {
            "profile": profile,
            "services": services,
            "form": form,
        },
    )


def _sync_whatsapp_connection(connection):
    """Refresh status from provider; returns connection."""
    from .whatsapp import WhatsAppProviderError, get_provider

    try:
        state = get_provider(connection).connection_state(
            connection.instance_name
        )
    except WhatsAppProviderError as exc:
        connection.status = WhatsAppConnection.STATUS_ERROR
        connection.last_error = str(exc)
    else:
        if state == "open":
            if not connection.is_connected:
                connection.connected_at = timezone.now()
            connection.status = WhatsAppConnection.STATUS_CONNECTED
            connection.last_error = ""
            connection.phone_number = (
                connection.phone_number
                or connection.professional.whatsapp_number
            )
            # Keep legacy field in sync for older screens/schemas.
            ProfessionalProfile.objects.filter(
                pk=connection.professional_id
            ).update(whatsapp_session_status="CONNECTED")
        elif state == "connecting":
            connection.status = WhatsAppConnection.STATUS_CONNECTING
        else:
            connection.status = WhatsAppConnection.STATUS_DISCONNECTED
            ProfessionalProfile.objects.filter(
                pk=connection.professional_id
            ).update(whatsapp_session_status="DISCONNECTED")
    connection.last_checked_at = timezone.now()
    connection.save()
    return connection


@login_required
@professional_access_required
def whatsapp_connection_view(request):
    profile = get_object_or_404(ProfessionalProfile, user=request.user)
    connection = WhatsAppConnection.for_professional(profile)
    return render(
        request,
        "appointments/whatsapp_connection.html",
        {"profile": profile, "connection": connection},
    )


@login_required
@professional_access_required
@require_POST
def whatsapp_connect_view(request):
    """Start QR pairing for the logged-in business only.

    QR is returned once to the owner and never persisted/logged.
    """
    from .whatsapp import WhatsAppProviderError, get_provider

    profile = get_object_or_404(ProfessionalProfile, user=request.user)
    connection = WhatsAppConnection.for_professional(profile)
    try:
        qr = get_provider(connection).connect(connection.instance_name)
    except WhatsAppProviderError as exc:
        connection.status = WhatsAppConnection.STATUS_ERROR
        connection.last_error = str(exc)
        connection.last_checked_at = timezone.now()
        connection.save()
        return JsonResponse(
            {"status": connection.status, "error": str(exc)}, status=502
        )
    connection.status = WhatsAppConnection.STATUS_CONNECTING
    connection.last_error = ""
    connection.last_checked_at = timezone.now()
    connection.save()
    return JsonResponse({
        "status": connection.status,
        "qr_base64": qr.get("base64", ""),
        "pairing_code": qr.get("pairingCode", ""),
    })


@login_required
@professional_access_required
def whatsapp_status_view(request):
    profile = get_object_or_404(ProfessionalProfile, user=request.user)
    connection = _sync_whatsapp_connection(
        WhatsAppConnection.for_professional(profile)
    )
    return JsonResponse({
        "status": connection.status,
        "connected": connection.is_connected,
        "phone_number": connection.phone_number,
        "error": connection.last_error,
    })


@login_required
@professional_access_required
@require_POST
def whatsapp_disconnect_view(request):
    from .whatsapp import WhatsAppProviderError, get_provider

    profile = get_object_or_404(ProfessionalProfile, user=request.user)
    connection = WhatsAppConnection.for_professional(profile)
    try:
        get_provider(connection).logout(connection.instance_name)
    except WhatsAppProviderError as exc:
        logger.warning("WhatsApp logout failed for %s: %s", profile.id, exc)
    connection.status = WhatsAppConnection.STATUS_DISCONNECTED
    connection.connected_at = None
    connection.last_checked_at = timezone.now()
    connection.save()
    ProfessionalProfile.objects.filter(pk=profile.pk).update(
        whatsapp_session_status="DISCONNECTED"
    )
    return JsonResponse({"status": connection.status, "connected": False})
