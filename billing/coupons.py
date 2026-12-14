"""Coupon validation and redemption.

Redemption is the single place that enforces the marketing rules:
active window, total usage cap, one redemption per account/e-mail and
no stacking on a subscription. Callers run inside a transaction; the
coupon row is locked so two simultaneous redemptions cannot both pass
the usage cap.
"""

from django.db.models import Q
from django.utils import timezone

from billing.models import Coupon, CouponRedemption


class CouponError(Exception):
    """User-facing coupon problem (invalid, expired, exhausted, reused)."""


def normalize_coupon_code(code):
    return (code or "").strip().upper()


def _validate_coupon(coupon, expected_kinds, now):
    if expected_kinds and coupon.kind not in expected_kinds:
        if coupon.kind == Coupon.KIND_FREE_DAYS:
            raise CouponError(
                "Este cupom concede dias gratuitos e deve ser usado "
                "na criação da conta."
            )
        raise CouponError(
            "Este cupom é de desconto e deve ser usado no checkout."
        )

    if not coupon.is_active:
        raise CouponError("Este cupom não está mais ativo.")

    if coupon.starts_at and now < coupon.starts_at:
        raise CouponError("Este cupom ainda não começou a valer.")

    if coupon.expires_at and now >= coupon.expires_at:
        raise CouponError("Este cupom já venceu.")

    if coupon.max_redemptions is not None:
        used = coupon.redemptions.count()
        if used >= coupon.max_redemptions:
            raise CouponError(
                "Este cupom atingiu o limite de usos."
            )


def _already_redeemed(coupon, professional, email):
    identity = Q()
    if professional is not None:
        identity |= Q(professional=professional)
    if email:
        identity |= Q(customer_email=email)
    if not identity:
        return False
    return coupon.redemptions.filter(identity).exists()


def lock_coupon(code, expected_kinds=None, professional=None, email=""):
    """Lock and validate a coupon for redemption.

    Must be called inside ``transaction.atomic()``. Returns the locked
    coupon; raises :class:`CouponError` with a message safe to show.
    """
    code = normalize_coupon_code(code)
    email = (email or "").strip().lower()

    try:
        coupon = (
            Coupon.objects.select_for_update()
            .get(code=code)
        )
    except Coupon.DoesNotExist as exc:
        raise CouponError("Cupom não encontrado.") from exc

    _validate_coupon(coupon, expected_kinds, timezone.now())

    if _already_redeemed(coupon, professional, email):
        raise CouponError(
            "Este cupom já foi usado por esta conta."
        )

    return coupon


def redeem_coupon(
    coupon,
    professional=None,
    email="",
    subscription=None,
    discount_amount=0,
    free_days_granted=0,
):
    """Record the redemption of an already locked/validated coupon."""
    if subscription is not None and (
        subscription.coupon_redemptions.exists()
    ):
        raise CouponError(
            "Já existe um cupom aplicado a esta compra. "
            "Cupons não são acumuláveis."
        )

    return CouponRedemption.objects.create(
        coupon=coupon,
        professional=professional,
        customer_email=(email or "").strip().lower(),
        subscription=subscription,
        discount_amount=discount_amount,
        free_days_granted=free_days_granted,
    )
