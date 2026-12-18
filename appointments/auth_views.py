from datetime import timedelta
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.decorators import method_decorator
from django.views.generic import FormView

from core.rate_limit import rate_limit

from billing.coupons import CouponError, lock_coupon, redeem_coupon
from billing.models import BillingSettings, Coupon, FreeTrial, Subscription

from .forms import ProfessionalSignUpForm
from .models import ProfessionalProfile
from appointments.email_tasks import send_welcome_email

@method_decorator(
    rate_limit("signup", limit=5, window_seconds=3600),
    name="dispatch",
)
class SignUpView(FormView):
    template_name = "registration/signup.html"
    form_class = ProfessionalSignUpForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect("appointments_dashboard")

        return super().dispatch(request, *args, **kwargs)

    def get_subscription_id(self):
        return (
            self.request.POST.get("subscription", "").strip()
            or self.request.GET.get("subscription", "").strip()
        )

    def get_subscription(self):
        subscription_id = self.get_subscription_id()

        if not subscription_id:
            return None

        try:
            return Subscription.objects.get(pk=subscription_id)
        except (
            Subscription.DoesNotExist,
            ValueError,
            ValidationError,
        ):
            return None

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["subscription"] = self.get_subscription()
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        coupon_code = (
            self.request.GET.get("cupom", "").strip()
            or self.request.GET.get("coupon", "").strip()
        )
        if coupon_code:
            initial["coupon_code"] = coupon_code.upper()
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["next"] = (
            self.request.POST.get("next")
            or self.request.GET.get("next", "")
        )
        context["subscription_id"] = self.get_subscription_id()
        return context

    def form_valid(self, form):
        subscription_id = self.get_subscription_id()

        with transaction.atomic():
            subscription = None

            if subscription_id:
                try:
                    subscription = (
                        Subscription.objects.select_for_update()
                        .get(pk=subscription_id)
                    )
                except (
                    Subscription.DoesNotExist,
                    ValueError,
                    ValidationError,
                ):
                    form.add_error(
                        None,
                        "Não encontramos uma compra válida para este cadastro.",
                    )
                    return self.form_invalid(form)

                if subscription.status != Subscription.STATUS_ACTIVE:
                    form.add_error(
                        None,
                        "Sua assinatura ainda não foi confirmada. "
                        "Aguarde a confirmação do pagamento antes de criar "
                        "sua conta.",
                    )
                    return self.form_invalid(form)

                if subscription.professional_id is not None:
                    form.add_error(
                        None,
                        "Esta assinatura já está vinculada a uma conta.",
                    )
                    return self.form_invalid(form)

                email = form.cleaned_data["email"].strip().lower()
                subscription_email = (
                    subscription.customer_email.strip().lower()
                )

                if email != subscription_email:
                    form.add_error(
                        "email",
                        "Use o mesmo e-mail informado na compra.",
                    )
                    return self.form_invalid(form)

                if subscription.customer_whatsapp:
                    whatsapp_number = (
                        form.cleaned_data["whatsapp_number"].strip()
                    )
                    subscription_whatsapp = (
                        subscription.customer_whatsapp.strip()
                    )

                    if whatsapp_number != subscription_whatsapp:
                        form.add_error(
                            "whatsapp_number",
                            "Use o WhatsApp informado na compra.",
                        )
                        return self.form_invalid(form)

            coupon_code = form.cleaned_data.get("coupon_code", "")
            coupon = None

            if coupon_code and subscription:
                form.add_error(
                    "coupon_code",
                    "Cupom de dias gratuitos vale para contas novas "
                    "sem compra. Cupons de desconto são aplicados "
                    "no checkout.",
                )
                transaction.set_rollback(True)
                return self.form_invalid(form)

            if coupon_code:
                try:
                    coupon = lock_coupon(
                        coupon_code,
                        expected_kinds={Coupon.KIND_FREE_DAYS},
                        email=form.cleaned_data["email"],
                    )
                except CouponError as exc:
                    form.add_error("coupon_code", str(exc))
                    transaction.set_rollback(True)
                    return self.form_invalid(form)

            user = form.save()
            profile = ProfessionalProfile.objects.get(user=user)

            if not subscription:
                billing_settings, _ = BillingSettings.objects.get_or_create(
                    pk=1,
                    defaults={
                        "trial_enabled": True,
                        "trial_duration_days": 15,
                    },
                )

                base_trial_days = (
                    billing_settings.trial_duration_days
                    if billing_settings and billing_settings.trial_enabled
                    else 0
                )
                coupon_days = coupon.free_days if coupon else 0

                if base_trial_days or coupon_days:
                    started_at = timezone.now()

                    FreeTrial.objects.create(
                        professional=profile,
                        started_at=started_at,
                        expires_at=started_at + timedelta(
                            days=base_trial_days + coupon_days
                        ),
                    )

                if coupon:
                    redeem_coupon(
                        coupon,
                        professional=profile,
                        email=form.cleaned_data["email"],
                        free_days_granted=coupon.free_days,
                    )

            transaction.on_commit(
                lambda: send_welcome_email.delay(str(profile.pk))
            )

            if subscription:
                subscription.professional = profile
                subscription.save(update_fields=["professional"])

        login(self.request, user)

        next_url = (
            self.request.POST.get("next")
            or self.request.GET.get("next")
        )
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={self.request.get_host()},
            require_https=self.request.is_secure(),
        ):
            return redirect(next_url)

        return redirect("appointments_dashboard")


@method_decorator(
    rate_limit("login", limit=10, window_seconds=300),
    name="dispatch",
)
class ProfessionalLoginView(LoginView):
    template_name = "registration/login.html"
    redirect_authenticated_user = True
    next_page = "appointments_dashboard"


class ProfessionalLogoutView(LogoutView):
    next_page = "home"
