from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from appointments.models import ProfessionalProfile
from billing.models import (
    PROVIDER_MERCADO_PAGO,
    BillingPlan,
    BillingSettings,
    Coupon,
    CouponRedemption,
    FreeTrial,
    Subscription,
)


def make_coupon(**overrides):
    defaults = {
        "code": "NATAL30",
        "kind": Coupon.KIND_DISCOUNT_PERCENT,
        "discount_percent": 30,
    }
    defaults.update(overrides)
    return Coupon.objects.create(**defaults)


class CouponModelTests(TestCase):
    def test_code_is_normalized_to_uppercase(self):
        coupon = make_coupon(code=" natal30 ")
        self.assertEqual(coupon.code, "NATAL30")

    def test_clean_rejects_value_from_another_kind(self):
        coupon = Coupon(
            code="MIX",
            kind=Coupon.KIND_FREE_DAYS,
            free_days=10,
            discount_percent=10,
        )
        with self.assertRaises(ValidationError):
            coupon.full_clean()

    def test_clean_rejects_inverted_validity_window(self):
        now = timezone.now()
        coupon = Coupon(
            code="JANELA",
            kind=Coupon.KIND_FREE_DAYS,
            free_days=10,
            starts_at=now,
            expires_at=now - timedelta(days=1),
        )
        with self.assertRaises(ValidationError):
            coupon.full_clean()

    def test_percent_discount_is_rounded(self):
        coupon = make_coupon(discount_percent=50)
        self.assertEqual(
            coupon.discount_for(Decimal("19.90")),
            Decimal("9.95"),
        )

    def test_discount_never_makes_checkout_zero(self):
        coupon = make_coupon(
            code="TOTAL",
            discount_percent=100,
        )
        self.assertEqual(
            coupon.discount_for(Decimal("19.90")),
            Decimal("19.89"),
        )

    def test_fixed_discount_is_capped_at_price_minus_one_cent(self):
        coupon = make_coupon(
            code="FIXO",
            kind=Coupon.KIND_DISCOUNT_AMOUNT,
            discount_percent=None,
            discount_amount=Decimal("50.00"),
        )
        self.assertEqual(
            coupon.discount_for(Decimal("19.90")),
            Decimal("19.89"),
        )


class CouponCheckoutTests(TestCase):
    def setUp(self):
        BillingSettings.objects.update_or_create(
            pk=1,
            defaults={"checkout_provider": PROVIDER_MERCADO_PAGO},
        )
        self.plan = BillingPlan.objects.create(
            code="pix-30",
            name="Pix 30 dias",
            amount=Decimal("19.90"),
            billing_type=BillingPlan.TYPE_ONE_TIME,
            payment_method=BillingPlan.PAYMENT_PIX,
            access_days=30,
        )
        self.url = reverse(
            "billing:checkout",
            kwargs={"plan_code": self.plan.code},
        )
        self.data = {
            "email": "cliente@example.com",
            "whatsapp_number": "11999999999",
        }

    def post_checkout(self, coupon_code=""):
        return self.client.post(
            self.url,
            {**self.data, "coupon_code": coupon_code},
        )

    @patch("billing.views.create_mercado_pago_checkout")
    def test_percent_coupon_reduces_subscription_amount(self, mock):
        mock.return_value = {
            "id": "checkout-1",
            "url": "https://mp.example/checkout/1",
        }
        make_coupon()

        response = self.post_checkout("natal30")

        self.assertRedirects(
            response,
            "https://mp.example/checkout/1",
            fetch_redirect_response=False,
        )
        subscription = Subscription.objects.get()
        self.assertEqual(subscription.amount, Decimal("13.93"))
        redemption = CouponRedemption.objects.get()
        self.assertEqual(redemption.subscription, subscription)
        self.assertEqual(redemption.discount_amount, Decimal("5.97"))
        self.assertEqual(
            redemption.customer_email,
            "cliente@example.com",
        )

    @patch("billing.views.create_mercado_pago_checkout")
    def test_fixed_coupon_reduces_subscription_amount(self, mock):
        mock.return_value = {
            "id": "checkout-2",
            "url": "https://mp.example/checkout/2",
        }
        make_coupon(
            code="MENOS5",
            kind=Coupon.KIND_DISCOUNT_AMOUNT,
            discount_percent=None,
            discount_amount=Decimal("5.00"),
        )

        self.post_checkout("MENOS5")

        subscription = Subscription.objects.get()
        self.assertEqual(subscription.amount, Decimal("14.90"))

    def test_unknown_coupon_does_not_create_subscription(self):
        response = self.post_checkout("NAOEXISTE")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Subscription.objects.exists())
        self.assertContains(
            response,
            "Cupom não encontrado",
            status_code=400,
        )

    def test_expired_coupon_is_rejected(self):
        make_coupon(expires_at=timezone.now() - timedelta(days=1))

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_not_yet_started_coupon_is_rejected(self):
        make_coupon(starts_at=timezone.now() + timedelta(days=1))

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_inactive_coupon_is_rejected(self):
        make_coupon(is_active=False)

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_free_days_coupon_is_rejected_at_checkout(self):
        make_coupon(
            code="DIAS15",
            kind=Coupon.KIND_FREE_DAYS,
            discount_percent=None,
            free_days=15,
        )

        response = self.post_checkout("DIAS15")

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "criação da conta",
            status_code=400,
        )
        self.assertFalse(Subscription.objects.exists())

    @patch("billing.views.create_mercado_pago_checkout")
    def test_coupon_cannot_be_reused_by_same_email(self, mock):
        mock.return_value = {
            "id": "checkout-3",
            "url": "https://mp.example/checkout/3",
        }
        coupon = make_coupon()
        CouponRedemption.objects.create(
            coupon=coupon,
            customer_email="cliente@example.com",
            discount_amount=Decimal("5.97"),
        )

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Subscription.objects.exists())
        mock.assert_not_called()

    @patch("billing.views.create_mercado_pago_checkout")
    def test_usage_cap_is_enforced(self, mock):
        coupon = make_coupon(max_redemptions=1)
        CouponRedemption.objects.create(
            coupon=coupon,
            customer_email="outra@example.com",
            discount_amount=Decimal("5.97"),
        )

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "limite de usos",
            status_code=400,
        )
        self.assertFalse(Subscription.objects.exists())
        mock.assert_not_called()

    @patch("billing.views.create_mercado_pago_checkout")
    def test_second_coupon_does_not_stack_on_pending_purchase(
        self,
        mock,
    ):
        mock.return_value = {
            "id": "checkout-4",
            "url": "https://mp.example/checkout/4",
        }
        make_coupon()
        make_coupon(code="OUTRO10", discount_percent=10)

        self.post_checkout("NATAL30")
        # Simulate the provider checkout having failed to be created:
        # the pending purchase exists without a checkout URL.
        Subscription.objects.update(
            provider_checkout_id=None,
            provider_checkout_url="",
        )

        response = self.post_checkout("OUTRO10")

        self.assertEqual(response.status_code, 400)
        self.assertContains(
            response,
            "não são acumuláveis",
            status_code=400,
        )
        subscription = Subscription.objects.get()
        self.assertEqual(subscription.amount, Decimal("13.93"))
        self.assertEqual(CouponRedemption.objects.count(), 1)

    @patch("billing.views.create_mercado_pago_checkout")
    def test_same_coupon_resumes_pending_purchase(self, mock):
        mock.return_value = {
            "id": "checkout-5",
            "url": "https://mp.example/checkout/5",
        }
        make_coupon()

        self.post_checkout("NATAL30")
        response = self.post_checkout("NATAL30")

        self.assertRedirects(
            response,
            "https://mp.example/checkout/5",
            fetch_redirect_response=False,
        )
        self.assertEqual(Subscription.objects.count(), 1)
        self.assertEqual(CouponRedemption.objects.count(), 1)

    def test_coupon_cannot_be_applied_after_checkout_created(self):
        make_coupon()
        Subscription.objects.create(
            customer_email="cliente@example.com",
            plan=Subscription.PLAN_PIX,
            billing_plan=self.plan,
            amount=self.plan.amount,
            status=Subscription.STATUS_PENDING,
            provider=PROVIDER_MERCADO_PAGO,
            provider_checkout_id="checkout-6",
            provider_checkout_url="https://mp.example/checkout/6",
        )

        response = self.post_checkout("NATAL30")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(CouponRedemption.objects.exists())

    def test_checkout_prefills_coupon_from_marketing_link(self):
        response = self.client.get(self.url, {"cupom": "natal30"})

        self.assertContains(response, 'value="NATAL30"')


class CouponSignupTests(TestCase):
    def setUp(self):
        self.url = reverse("accounts:signup")
        self.data = {
            "username": "novacliente",
            "first_name": "Nova Cliente",
            "email": "nova@example.com",
            "whatsapp_number": "11999999999",
            "slug": "nova-cliente",
            "password1": "SafeTestPassword123!",
            "password2": "SafeTestPassword123!",
        }

    def test_free_days_coupon_extends_trial(self):
        make_coupon(
            code="DIAS15",
            kind=Coupon.KIND_FREE_DAYS,
            discount_percent=None,
            free_days=15,
        )

        response = self.client.post(
            self.url,
            {**self.data, "coupon_code": "dias15"},
        )

        self.assertRedirects(
            response,
            reverse("appointments_dashboard"),
            fetch_redirect_response=False,
        )
        profile = ProfessionalProfile.objects.get(
            user__username="novacliente",
        )
        trial = FreeTrial.objects.get(professional=profile)
        self.assertGreater(
            trial.expires_at - trial.started_at,
            timedelta(days=29, hours=23),
        )
        redemption = CouponRedemption.objects.get()
        self.assertEqual(redemption.professional, profile)
        self.assertEqual(redemption.free_days_granted, 15)

    def test_free_days_coupon_works_when_trial_is_disabled(self):
        BillingSettings.objects.create(
            trial_enabled=False,
            trial_duration_days=15,
        )
        make_coupon(
            code="DIAS10",
            kind=Coupon.KIND_FREE_DAYS,
            discount_percent=None,
            free_days=10,
        )

        self.client.post(
            self.url,
            {**self.data, "coupon_code": "DIAS10"},
        )

        profile = ProfessionalProfile.objects.get(
            user__username="novacliente",
        )
        trial = FreeTrial.objects.get(professional=profile)
        self.assertGreater(
            trial.expires_at - trial.started_at,
            timedelta(days=9, hours=23),
        )
        self.assertLessEqual(
            trial.expires_at - trial.started_at,
            timedelta(days=10),
        )

    def test_invalid_coupon_blocks_signup_without_creating_user(self):
        response = self.client.post(
            self.url,
            {**self.data, "coupon_code": "NAOEXISTE"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="novacliente").exists(),
        )
        self.assertFalse(CouponRedemption.objects.exists())

    def test_discount_coupon_is_rejected_at_signup(self):
        make_coupon()

        response = self.client.post(
            self.url,
            {**self.data, "coupon_code": "NATAL30"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="novacliente").exists(),
        )

    def test_coupon_already_used_by_email_is_rejected_at_signup(self):
        coupon = make_coupon(
            code="DIAS15",
            kind=Coupon.KIND_FREE_DAYS,
            discount_percent=None,
            free_days=15,
        )
        CouponRedemption.objects.create(
            coupon=coupon,
            customer_email="nova@example.com",
            free_days_granted=15,
        )

        response = self.client.post(
            self.url,
            {**self.data, "coupon_code": "DIAS15"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="novacliente").exists(),
        )

    def test_signup_prefills_coupon_from_marketing_link(self):
        response = self.client.get(self.url, {"cupom": "dias15"})

        self.assertContains(response, 'value="DIAS15"')
