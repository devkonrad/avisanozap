
import re
from functools import wraps
from urllib.parse import quote

from django.conf import settings
from django.shortcuts import render
from django.utils import timezone

from appointments.models import ProfessionalProfile

from .models import (
    BillingPlan,
    FreeTrial,
    PROVIDER_MERCADO_PAGO,
    Subscription,
)


def professional_access_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        profile = ProfessionalProfile.objects.filter(
            user=request.user,
        ).first()

        now = timezone.now()

        has_active_subscription = False
        has_active_trial = False

        if profile:
            has_active_subscription = Subscription.objects.filter(
                professional=profile,
                provider=PROVIDER_MERCADO_PAGO,
                status=Subscription.STATUS_ACTIVE,
                expires_at__gt=now,
            ).exists()

            has_active_trial = FreeTrial.objects.filter(
                professional=profile,
                status=FreeTrial.STATUS_ACTIVE,
                expires_at__gt=now,
            ).exists()

        if not (has_active_subscription or has_active_trial):
            billing_plan = BillingPlan.objects.filter(
                is_active=True,
            ).order_by("sort_order", "name").first()

            support_phone = re.sub(
                r"\D",
                "",
                getattr(settings, "WHATSAPP_SUPPORT_PHONE", ""),
            )

            context = {
                "billing_plan": billing_plan,
                "whatsapp_support_url": (
                    f"https://wa.me/{support_phone}"
                    f"?text={quote('Olá! Gostaria de ajuda para regularizar meu acesso ao AvisanoZap.')}"
                    if support_phone
                    else ""
                ),
            }

            return render(
                request,
                "billing/access_blocked.html",
                context,
                status=403,
            )

        return view_func(request, *args, **kwargs)

    return wrapper
