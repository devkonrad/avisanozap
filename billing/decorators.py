
from functools import wraps

from django.shortcuts import render
from django.utils import timezone

from appointments.models import ProfessionalProfile

from .models import FreeTrial, Subscription, PROVIDER_MERCADO_PAGO


def professional_access_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        profile = ProfessionalProfile.objects.filter(
            user=request.user,
        ).first()

        if profile is None:
            return render(
                request,
                "billing/access_blocked.html",
                status=403,
            )

        now = timezone.now()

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
            return render(
                request,
                "billing/access_blocked.html",
                status=403,
            )

        return view_func(request, *args, **kwargs)

    return wrapper
