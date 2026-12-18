
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from appointments.models import ProfessionalProfile
from core.rate_limit import rate_limit
from billing.analytics import create_ga4_event
from billing.coupons import CouponError, lock_coupon, redeem_coupon
from billing.forms import CheckoutEmailForm
from billing.models import (
    PROVIDER_ASAAS,
    PROVIDER_MERCADO_PAGO,
    BillingPlan,
    BillingSettings,
    Coupon,
    MercadoPagoWebhookEvent,
    Subscription,
)
from billing.services.asaas import (
    AsaasError,
    create_checkout as create_asaas_checkout,
)
from billing.services.mercado_pago import (
    MercadoPagoError,
    create_checkout as create_mercado_pago_checkout,
    validate_webhook_signature,
)
from billing.services.mercado_pago_webhooks import (
    MercadoPagoWebhookProcessingError,
    process_mercado_pago_order,
)

logger = logging.getLogger(__name__)


def _track_begin_checkout(subscription, plan):
    """Track the first successful checkout initialization."""
    if subscription.provider != PROVIDER_MERCADO_PAGO:
        return

    create_ga4_event(
        event_id=f"begin_checkout:{subscription.pk}",
        event_name="begin_checkout",
        client_id=subscription.ga_client_id,
        session_id=subscription.ga_session_id,
        params={
            "currency": "BRL",
            "value": float(subscription.amount),
            "items": [
                {
                    "item_id": plan.code,
                    "item_name": plan.name,
                    "price": float(subscription.amount),
                    "quantity": 1,
                }
            ],
        },
    )


@rate_limit("checkout", limit=30, window_seconds=3600)
def checkout(request, plan_code):
    plan = get_object_or_404(
        BillingPlan,
        code=plan_code,
        is_active=True,
    )
    profile = None

    if request.user.is_authenticated:
        profile = ProfessionalProfile.objects.filter(
            user=request.user,
        ).first()

    if profile:
        email = profile.user.email.strip().lower()
        initial = {
            "email": email,
            "whatsapp_number": profile.whatsapp_number,
            "coupon_code": (
                request.GET.get("cupom", "").strip().upper()
                or request.GET.get("coupon", "").strip().upper()
            ),
        }
        email_form = CheckoutEmailForm(
            request.POST if request.method == "POST" else None,
            initial=initial,
        )
    elif request.method == "POST":
        email_form = CheckoutEmailForm(request.POST)
    else:
        email_form = CheckoutEmailForm(
            initial={
                "email": (
                    request.user.email
                    if request.user.is_authenticated
                    else ""
                ),
                "coupon_code": (
                    request.GET.get("cupom", "").strip().upper()
                    or request.GET.get("coupon", "").strip().upper()
                ),
            },
        )

    if request.method == "GET":
        return render(
            request,
            "billing/checkout_confirm.html",
            {
                "plan": plan,
                "email_form": email_form,
                "ga4_measurement_id": settings.GA4_MEASUREMENT_ID,
            },
        )

    if request.method != "POST":
        return redirect("home")

    if not email_form.is_valid():
        return render(
            request,
            "billing/checkout_confirm.html",
            {
                "plan": plan,
                "email_form": email_form,
                "ga4_measurement_id": settings.GA4_MEASUREMENT_ID,
            },
            status=400,
        )

    email = email_form.cleaned_data["email"].strip().lower()
    whatsapp_number = email_form.cleaned_data["whatsapp_number"]
    coupon_code = email_form.cleaned_data.get("coupon_code", "")

    def coupon_error(message):
        email_form.add_error("coupon_code", message)
        return render(
            request,
            "billing/checkout_confirm.html",
            {
                "plan": plan,
                "email_form": email_form,
                "ga4_measurement_id": settings.GA4_MEASUREMENT_ID,
            },
            status=400,
        )

    ga_client_id = request.POST.get("ga_client_id", "").strip()[:100]
    ga_session_id = request.POST.get("ga_session_id", "").strip()[:100]

    open_statuses = [
        Subscription.STATUS_PENDING,
        Subscription.STATUS_ACTIVE,
    ]
    subscriptions = Subscription.objects.filter(
        status__in=open_statuses,
    )

    if profile:
        subscriptions = subscriptions.filter(
            professional=profile,
        )
    else:
        subscriptions = subscriptions.filter(
            professional__isnull=True,
            customer_email=email,
        )

    existing = subscriptions.first()

    if existing and existing.status == Subscription.STATUS_ACTIVE:
        messages.info(
            request,
            "Você já possui uma assinatura ativa.",
        )
        return redirect("home")

    if existing and existing.billing_plan_id != plan.id:
        messages.error(
            request,
            "Já existe uma compra em andamento para este cadastro. "
            "Retome o checkout anterior antes de escolher outro plano.",
        )
        return redirect("home")

    if existing:
        subscription = existing
        provider = subscription.provider

        if coupon_code:
            redemption = (
                subscription.coupon_redemptions
                .select_related("coupon")
                .first()
            )
            if redemption and redemption.coupon.code != coupon_code:
                return coupon_error(
                    "Já existe um cupom aplicado a esta compra. "
                    "Cupons não são acumuláveis."
                )
            if not redemption and subscription.provider_checkout_url:
                return coupon_error(
                    "O checkout desta compra já foi criado sem cupom "
                    "e o valor não pode ser alterado. Conclua ou "
                    "aguarde o vencimento para usar o cupom."
                )
            if not redemption:
                try:
                    with transaction.atomic():
                        coupon = lock_coupon(
                            coupon_code,
                            expected_kinds={
                                Coupon.KIND_DISCOUNT_PERCENT,
                                Coupon.KIND_DISCOUNT_AMOUNT,
                            },
                            professional=profile,
                            email=email,
                        )
                        discount = coupon.discount_for(plan.amount)
                        subscription.amount = plan.amount - discount
                        subscription.save(
                            update_fields=["amount", "updated_at"],
                        )
                        redeem_coupon(
                            coupon,
                            professional=profile,
                            email=email,
                            subscription=subscription,
                            discount_amount=discount,
                        )
                except CouponError as exc:
                    return coupon_error(str(exc))

        subscription.customer_email = email
        subscription.customer_whatsapp = whatsapp_number

        update_fields = [
            "customer_email",
            "customer_whatsapp",
            "updated_at",
        ]

        if ga_client_id:
            subscription.ga_client_id = ga_client_id
            update_fields.append("ga_client_id")

        if ga_session_id:
            subscription.ga_session_id = ga_session_id
            update_fields.append("ga_session_id")

        subscription.save(update_fields=update_fields)

    else:
        billing_settings = BillingSettings.objects.filter(
            pk=1,
        ).first()
        provider = (
            billing_settings.checkout_provider
            if billing_settings and billing_settings.checkout_provider
            else PROVIDER_MERCADO_PAGO
        )

        if provider not in {
            PROVIDER_ASAAS,
            PROVIDER_MERCADO_PAGO,
        }:
            messages.error(
                request,
                "O meio de pagamento está indisponível no momento.",
            )
            return redirect("home")

        subscription_plan = (
            Subscription.PLAN_MONTHLY
            if plan.billing_type == BillingPlan.TYPE_MONTHLY
            else Subscription.PLAN_PIX
        )

        try:
            with transaction.atomic():
                coupon = None
                discount = 0
                if coupon_code:
                    coupon = lock_coupon(
                        coupon_code,
                        expected_kinds={
                            Coupon.KIND_DISCOUNT_PERCENT,
                            Coupon.KIND_DISCOUNT_AMOUNT,
                        },
                        professional=profile,
                        email=email,
                    )
                    discount = coupon.discount_for(plan.amount)

                subscription = Subscription.objects.create(
                    professional=profile,
                    customer_email=email,
                    customer_whatsapp=whatsapp_number,
                    plan=subscription_plan,
                    billing_plan=plan,
                    amount=plan.amount - discount,
                    status=Subscription.STATUS_PENDING,
                    provider=provider,
                    ga_client_id=ga_client_id,
                    ga_session_id=ga_session_id,
                )

                if coupon:
                    redeem_coupon(
                        coupon,
                        professional=profile,
                        email=email,
                        subscription=subscription,
                        discount_amount=discount,
                    )
        except CouponError as exc:
            return coupon_error(str(exc))
        except IntegrityError:
            messages.error(
                request,
                "Já existe uma compra em andamento para este cadastro. "
                "Tente retomar o checkout anterior.",
            )
            return redirect("home")

    if subscription.provider_checkout_url:
        _track_begin_checkout(subscription, plan)
        return redirect(subscription.provider_checkout_url)

    callback_url = request.build_absolute_uri(
        reverse(
            "billing:checkout_return",
            kwargs={"subscription_id": subscription.id},
        ),
    )

    try:
        if provider == PROVIDER_ASAAS:
            checkout_data = create_asaas_checkout(
                subscription,
                plan,
                callback_url,
            )
        else:
            checkout_data = create_mercado_pago_checkout(
                subscription,
                plan,
                callback_url,
                payer_email=email,
            )
    except (AsaasError, MercadoPagoError):
        logger.exception(
            "Failed to create checkout for subscription %s.",
            subscription.id,
        )
        messages.error(
            request,
            "Não foi possível iniciar o pagamento. "
            "Tente novamente em instantes.",
        )
        return redirect("home")

    subscription.provider_checkout_id = checkout_data["id"]
    subscription.provider_checkout_url = checkout_data["url"]

    if (
        provider == PROVIDER_MERCADO_PAGO
        and plan.billing_type == BillingPlan.TYPE_MONTHLY
    ):
        subscription.provider_subscription_id = (
            checkout_data.get("subscription_id", checkout_data["id"])
        )

    subscription.save(
        update_fields=[
            "provider_checkout_id",
            "provider_checkout_url",
            "provider_subscription_id",
            "updated_at",
        ],
    )

    _track_begin_checkout(subscription, plan)

    return redirect(subscription.provider_checkout_url)


def checkout_return(request, subscription_id):
    subscription = get_object_or_404(
        Subscription,
        pk=subscription_id,
    )

    return render(
        request,
        "billing/checkout_return.html",
        {
            "subscription": subscription,
            "signup_url": (
                f"{reverse('accounts:signup')}"
                f"?subscription={subscription.id}"
            ),
        },
    )


@csrf_exempt
def mercado_pago_webhook(request):
    """Validate, store, and process Mercado Pago webhook notifications."""
    if request.method != "POST":
        return HttpResponse(status=405)

    secret = settings.MERCADO_PAGO_WEBHOOK_SECRET
    if not secret:
        logger.error("Mercado Pago webhook secret is not configured.")
        return HttpResponse(status=503)

    data_id = request.GET.get("data.id", "")
    is_valid = validate_webhook_signature(
        signature=request.headers.get("x-signature", ""),
        request_id=request.headers.get("x-request-id", ""),
        data_id=data_id,
        secret=secret,
    )

    if not is_valid:
        logger.warning(
            "Rejected Mercado Pago webhook with invalid signature.",
        )
        return HttpResponse(status=401)

    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {"error": "Invalid JSON payload."},
            status=400,
        )

    if not isinstance(payload, dict):
        return JsonResponse(
            {"error": "Invalid webhook payload."},
            status=400,
        )

    event_type = str(
        payload.get("action") or payload.get("type") or "unknown"
    )

    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}

    order_id = str(data.get("id") or data_id)

    if not order_id:
        return JsonResponse(
            {"error": "Missing webhook order ID."},
            status=400,
        )

    event_id = str(
        payload.get("id") or f"{event_type}:{order_id}"
    )

    event, _ = MercadoPagoWebhookEvent.objects.get_or_create(
        event_id=event_id,
        defaults={
            "event_type": event_type,
            "payload": payload,
        },
    )

    if event.status == MercadoPagoWebhookEvent.STATUS_PROCESSED:
        return HttpResponse(status=200)

    if not event_type.startswith("order"):
        event.status = MercadoPagoWebhookEvent.STATUS_PROCESSED
        event.processed_at = timezone.now()
        event.error_message = ""
        event.save(
            update_fields=[
                "status",
                "processed_at",
                "error_message",
            ],
        )
        return HttpResponse(status=200)

    event.status = MercadoPagoWebhookEvent.STATUS_PROCESSING
    event.error_message = ""
    event.save(
        update_fields=["status", "error_message"],
    )

    try:
        order_processed = process_mercado_pago_order(order_id)
    except MercadoPagoError as exc:
        event.status = MercadoPagoWebhookEvent.STATUS_FAILED
        event.error_message = str(exc)[:2000]
        event.save(
            update_fields=["status", "error_message"],
        )
        logger.exception("Mercado Pago order processing failed.")
        return HttpResponse(status=500)
    except MercadoPagoWebhookProcessingError as exc:
        event.status = MercadoPagoWebhookEvent.STATUS_FAILED
        event.error_message = str(exc)[:2000]
        event.save(
            update_fields=["status", "error_message"],
        )
        logger.warning("Mercado Pago order rejected: %s", exc)
        return HttpResponse(status=200)

    if not order_processed:
        event.status = MercadoPagoWebhookEvent.STATUS_RECEIVED
        event.processed_at = None
        event.error_message = ""
        event.save(
            update_fields=[
                "status",
                "processed_at",
                "error_message",
            ],
        )
        return HttpResponse(status=200)

    event.status = MercadoPagoWebhookEvent.STATUS_PROCESSED
    event.processed_at = timezone.now()
    event.error_message = ""
    event.save(
        update_fields=[
            "status",
            "processed_at",
            "error_message",
        ],
    )

    return HttpResponse(status=200)
