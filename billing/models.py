import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

PROVIDER_ASAAS = "ASAAS"
PROVIDER_MERCADO_PAGO = "MERCADO_PAGO"

PROVIDER_CHOICES = [
    (PROVIDER_ASAAS, "Asaas"),
    (PROVIDER_MERCADO_PAGO, "Mercado Pago"),
]

class BillingPlan(models.Model):
    TYPE_MONTHLY = 'MONTHLY'
    TYPE_ONE_TIME = 'ONE_TIME'

    TYPE_CHOICES = [
        (TYPE_MONTHLY, 'Recorrente mensal'),
        (TYPE_ONE_TIME, 'Pagamento único'),
    ]

    PAYMENT_PIX = 'PIX'
    PAYMENT_CREDIT_CARD = 'CREDIT_CARD'
    PAYMENT_BOTH = 'BOTH'

    PAYMENT_CHOICES = [
        (PAYMENT_PIX, 'Pix'),
        (PAYMENT_CREDIT_CARD, 'Cartão de crédito'),
        (PAYMENT_BOTH, 'Pix e cartão de crédito'),
    ]

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    billing_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default=TYPE_ONE_TIME,
    )
    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_CHOICES,
        default=PAYMENT_PIX,
    )
    access_days = models.PositiveSmallIntegerField(default=30)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name = 'Plano'
        verbose_name_plural = 'Planos'

    def clean(self):
        super().clean()

        if self.billing_type == self.TYPE_MONTHLY:
            if self.payment_method != self.PAYMENT_CREDIT_CARD:
                from django.core.exceptions import ValidationError

                raise ValidationError({
                    'payment_method': (
                        'Planos recorrentes devem usar cartão de crédito.'
                    ),
                })

    def __str__(self):
        return f'{self.name} - R$ {self.amount}'


class Subscription(models.Model):
    PLAN_MONTHLY = 'MONTHLY'
    PLAN_PIX = 'PIX'

    PLAN_CHOICES = [
        (PLAN_MONTHLY, 'Mensal'),
        (PLAN_PIX, 'Pix por 30 dias'),
    ]

    STATUS_PENDING = 'PENDING'
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_CANCELED = 'CANCELED'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_PAST_DUE = 'PAST_DUE'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pendente'),
        (STATUS_ACTIVE, 'Ativo'),
        (STATUS_CANCELED, 'Cancelado'),
        (STATUS_EXPIRED, 'Expirado'),
        (STATUS_PAST_DUE, 'Em atraso'),
    ]

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    professional = models.ForeignKey(
        "appointments.ProfessionalProfile",
        on_delete=models.PROTECT,
        related_name="subscriptions",
        null=True,
        blank=True,
    )
    customer_email = models.EmailField(
        max_length=254,
        blank=True,
        default="",
    )
    customer_whatsapp = models.CharField(
        max_length=20,
        blank=True,
        default="",
    )
    ga_client_id = models.CharField(
        max_length=100,
        blank=True,
    )
    ga_session_id = models.CharField(
        max_length=100,
        blank=True,
    )
    plan = models.CharField(max_length=20, choices=PLAN_CHOICES)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    amount = models.DecimalField(max_digits=8, decimal_places=2)

    provider = models.CharField(
        max_length=20,
        choices=PROVIDER_CHOICES,
        default=PROVIDER_ASAAS,
    )
    provider_customer_id = models.CharField(
        max_length=100,
        blank=True,
    )
    provider_subscription_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )
    provider_checkout_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )
    provider_checkout_url = models.URLField(blank=True)

    billing_plan = models.ForeignKey(
        BillingPlan,
        on_delete=models.PROTECT,
        related_name='subscriptions',
        null=True,
        blank=True,
    )
    expiration_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    started_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'appointments_subscription'
        constraints = [
            models.UniqueConstraint(
                fields=['professional'],
                condition=Q(status__in=['PENDING', 'ACTIVE']),
                name='unique_open_subscription_per_professional',
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_subscription_id"],
                condition=(
                    Q(provider_subscription_id__isnull=False)
                    & ~Q(provider_subscription_id="")
                ),
                name="unique_provider_subscription_id",
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_checkout_id"],
                condition=(
                    Q(provider_checkout_id__isnull=False)
                    & ~Q(provider_checkout_id="")
                ),
                name="unique_provider_checkout_id",
            ),
            models.UniqueConstraint(
                fields=["customer_email"],
                condition=(
                    Q(professional__isnull=True)
                    & ~Q(customer_email="")
                    & Q(status__in=["PENDING", "ACTIVE"])
                ),
                name="unique_open_guest_subscription_per_email",
            ),
        ]

    def __str__(self):
        return (
            f'{self.professional} - {self.get_plan_display()} '
            f'({self.get_status_display()})'
        )


class Payment(models.Model):
    STATUS_PENDING = 'PENDING'
    STATUS_CONFIRMED = 'CONFIRMED'
    STATUS_RECEIVED = 'RECEIVED'
    STATUS_OVERDUE = 'OVERDUE'
    STATUS_REFUNDED = 'REFUNDED'
    STATUS_CANCELED = 'CANCELED'
    STATUS_FAILED = 'FAILED'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pendente'),
        (STATUS_CONFIRMED, 'Confirmado'),
        (STATUS_RECEIVED, 'Recebido'),
        (STATUS_OVERDUE, 'Vencido'),
        (STATUS_REFUNDED, 'Estornado'),
        (STATUS_CANCELED, 'Cancelado'),
        (STATUS_FAILED, 'Falhou'),
    ]

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )
    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.PROTECT,
        related_name='payments',
    )
    provider = models.CharField(
        max_length=20,
        choices=PROVIDER_CHOICES,
        default=PROVIDER_ASAAS,
    )
    provider_payment_id = models.CharField(
        max_length=100,
        null=True,
        blank=True,
    )
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    receipt_email_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    due_date = models.DateField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "appointments_payment"
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_payment_id"],
                condition=(
                    Q(provider_payment_id__isnull=False)
                    & ~Q(provider_payment_id="")
                ),
                name="unique_provider_payment_id",
            ),
        ]

    def __str__(self):
        return (
            f'{self.subscription.professional} - '
            f'R$ {self.amount} ({self.get_status_display()})'
        )


class BillingSettings(models.Model):
    checkout_provider = models.CharField(
        max_length=20,
        choices=PROVIDER_CHOICES,
        default=PROVIDER_MERCADO_PAGO,
        verbose_name="Provedor padrão de checkout",
        help_text=(
            "Provedor utilizado nas novas contratações. "
            "Assinaturas existentes mantêm seu provedor original."
        ),
    )
    reminder_business_days = models.PositiveSmallIntegerField(
        default=3,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(30),
        ],
        verbose_name='Antecedência do lembrete Pix (dias úteis)',
        help_text=(
            'Quantidade de dias úteis antes do vencimento '
            'para enviar o lembrete de pagamento.'
        ),
    )
    trial_enabled = models.BooleanField(
        default=True,
        verbose_name='Trial gratuito habilitado',
    )
    trial_duration_days = models.PositiveSmallIntegerField(
        default=15,
        validators=[MinValueValidator(7)],
        verbose_name='Duração do trial (dias)',
        help_text='Quando habilitado, o trial deve ter no mínimo 7 dias.',
    )

    class Meta:
        db_table = 'appointments_billingsettings'
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    reminder_business_days__gte=1,
                    reminder_business_days__lte=30,
                ),
                name='valid_billing_reminder_business_days',
            ),
            models.CheckConstraint(
                condition=(
                    Q(trial_enabled=False)
                    | Q(trial_duration_days__gte=7)
                ),
                name='valid_enabled_trial_duration',
            ),
        ]
        verbose_name = 'Configuração de cobrança'
        verbose_name_plural = 'Configurações de cobrança'

    def clean(self):
        super().clean()

        if self.trial_enabled and self.trial_duration_days < 7:
            from django.core.exceptions import ValidationError

            raise ValidationError({
                'trial_duration_days': (
                    'A duração do trial deve ser de pelo menos 7 dias.'
                ),
            })

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f'Lembrete Pix: {self.reminder_business_days} dias úteis; '
            f'Trial: {self.trial_duration_days} dias '
            f'({"habilitado" if self.trial_enabled else "desabilitado"})'
        )


class AsaasWebhookEvent(models.Model):
    STATUS_RECEIVED = 'RECEIVED'
    STATUS_PROCESSING = 'PROCESSING'
    STATUS_PROCESSED = 'PROCESSED'
    STATUS_FAILED = 'FAILED'

    STATUS_CHOICES = [
        (STATUS_RECEIVED, 'Recebido'),
        (STATUS_PROCESSING, 'Em processamento'),
        (STATUS_PROCESSED, 'Processado'),
        (STATUS_FAILED, 'Falhou'),
    ]

    event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_RECEIVED,
    )
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        db_table = 'appointments_asaaswebhookevent'
        ordering = ['-received_at']
        verbose_name = 'Evento de webhook Asaas'
        verbose_name_plural = 'Eventos de webhook Asaas'

    def __str__(self):
        return f'{self.event_type} - {self.event_id}'


class MercadoPagoWebhookEvent(models.Model):
    STATUS_RECEIVED = 'RECEIVED'
    STATUS_PROCESSING = 'PROCESSING'
    STATUS_PROCESSED = 'PROCESSED'
    STATUS_FAILED = 'FAILED'

    STATUS_CHOICES = [
        (STATUS_RECEIVED, 'Recebido'),
        (STATUS_PROCESSING, 'Em processamento'),
        (STATUS_PROCESSED, 'Processado'),
        (STATUS_FAILED, 'Falhou'),
    ]

    event_id = models.CharField(max_length=100, unique=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_RECEIVED,
    )
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)

    class Meta:
        db_table = 'appointments_mercadopagowebhookevent'
        ordering = ['-received_at']
        verbose_name = 'Evento de webhook Mercado Pago'
        verbose_name_plural = 'Eventos de webhook Mercado Pago'

    def __str__(self):
        return f'{self.event_type} - {self.event_id}'


class GA4Event(models.Model):
    EVENT_SIGN_UP = "sign_up"
    EVENT_BEGIN_CHECKOUT = "begin_checkout"
    EVENT_PURCHASE = "purchase"

    EVENT_CHOICES = [
        (EVENT_SIGN_UP, "Cadastro"),
        (EVENT_BEGIN_CHECKOUT, "Início do checkout"),
        (EVENT_PURCHASE, "Compra"),
    ]

    event_id = models.CharField(max_length=150, unique=True)
    event_name = models.CharField(
        max_length=50,
        choices=EVENT_CHOICES,
    )
    client_id = models.CharField(max_length=100)
    session_id = models.CharField(max_length=100, blank=True)
    params = models.JSONField(default=dict)
    sent_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "billing_ga4event"
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["sent_at", "created_at"],
                name="ga4_pending_events_idx",
            ),
        ]

    def __str__(self):
        return f"{self.event_name} - {self.event_id}"


class FreeTrial(models.Model):
    STATUS_ACTIVE = 'ACTIVE'
    STATUS_EXPIRED = 'EXPIRED'
    STATUS_CANCELED = 'CANCELED'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Ativo'),
        (STATUS_EXPIRED, 'Expirado'),
        (STATUS_CANCELED, 'Cancelado'),
    ]

    professional = models.OneToOneField(
        'appointments.ProfessionalProfile',
        on_delete=models.PROTECT,
        related_name='free_trial',
        verbose_name='Profissional',
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
        verbose_name='Status',
    )
    started_at = models.DateTimeField(
        verbose_name='Início do trial',
    )
    expires_at = models.DateTimeField(
        verbose_name='Vencimento do trial',
    )
    three_day_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    last_day_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    expired_message_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'billing_freetrial'
        ordering = ['-created_at']
        verbose_name = 'Trial gratuito'
        verbose_name_plural = 'Trials gratuitos'

    def __str__(self):
        return f'{self.professional} - {self.get_status_display()}'


class Coupon(models.Model):
    """Marketing coupon: extra free days or a checkout discount.

    A coupon has exactly one kind. ``free_days`` coupons are redeemed at
    signup and extend the trial; discount coupons are redeemed at checkout
    and reduce the amount sent to the payment provider. Coupons never stack:
    a subscription (and a signup) accepts at most one redemption.
    """

    KIND_FREE_DAYS = 'FREE_DAYS'
    KIND_DISCOUNT_PERCENT = 'DISCOUNT_PERCENT'
    KIND_DISCOUNT_AMOUNT = 'DISCOUNT_AMOUNT'

    KIND_CHOICES = [
        (KIND_FREE_DAYS, 'Dias gratuitos'),
        (KIND_DISCOUNT_PERCENT, 'Desconto percentual'),
        (KIND_DISCOUNT_AMOUNT, 'Desconto em valor (R$)'),
    ]

    code = models.CharField(
        max_length=40,
        unique=True,
        verbose_name='Código',
        help_text='Ex.: NATAL30. Não diferencia maiúsculas de minúsculas.',
    )
    description = models.CharField(
        max_length=160,
        blank=True,
        verbose_name='Descrição interna',
    )
    kind = models.CharField(
        max_length=20,
        choices=KIND_CHOICES,
        verbose_name='Tipo',
    )
    free_days = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name='Dias gratuitos',
        help_text='Preencha apenas para cupons de dias gratuitos.',
    )
    discount_percent = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        verbose_name='Desconto (%)',
        help_text='Preencha apenas para desconto percentual (1 a 100).',
    )
    discount_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name='Desconto (R$)',
        help_text='Preencha apenas para desconto em valor.',
    )
    starts_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Início da validade',
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Fim da validade',
    )
    max_redemptions = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name='Limite total de usos',
        help_text='Deixe vazio para usos ilimitados (ainda um por conta).',
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name='Ativo',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'billing_coupon'
        ordering = ['-created_at']
        verbose_name = 'Cupom'
        verbose_name_plural = 'Cupons'
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        kind='FREE_DAYS',
                        free_days__gt=0,
                        discount_percent__isnull=True,
                        discount_amount__isnull=True,
                    )
                    | Q(
                        kind='DISCOUNT_PERCENT',
                        discount_percent__gte=1,
                        discount_percent__lte=100,
                        free_days__isnull=True,
                        discount_amount__isnull=True,
                    )
                    | Q(
                        kind='DISCOUNT_AMOUNT',
                        discount_amount__gt=0,
                        free_days__isnull=True,
                        discount_percent__isnull=True,
                    )
                ),
                name='coupon_value_matches_kind',
            ),
            models.CheckConstraint(
                condition=(
                    Q(starts_at__isnull=True)
                    | Q(expires_at__isnull=True)
                    | Q(expires_at__gt=models.F('starts_at'))
                ),
                name='coupon_validity_window',
            ),
            models.CheckConstraint(
                condition=(
                    Q(max_redemptions__isnull=True)
                    | Q(max_redemptions__gt=0)
                ),
                name='coupon_max_redemptions_positive',
            ),
        ]

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        self.code = (self.code or '').strip().upper()
        errors = {}

        if self.kind == self.KIND_FREE_DAYS:
            if not self.free_days:
                errors['free_days'] = (
                    'Informe quantos dias gratuitos o cupom concede.'
                )
            if self.discount_percent is not None:
                errors['discount_percent'] = (
                    'Cupom de dias gratuitos não tem desconto percentual.'
                )
            if self.discount_amount is not None:
                errors['discount_amount'] = (
                    'Cupom de dias gratuitos não tem desconto em valor.'
                )
        elif self.kind == self.KIND_DISCOUNT_PERCENT:
            if not self.discount_percent:
                errors['discount_percent'] = (
                    'Informe o percentual de desconto.'
                )
            if self.free_days is not None:
                errors['free_days'] = (
                    'Cupom de desconto não concede dias gratuitos.'
                )
            if self.discount_amount is not None:
                errors['discount_amount'] = (
                    'Escolha desconto percentual ou em valor, não os dois.'
                )
        elif self.kind == self.KIND_DISCOUNT_AMOUNT:
            if not self.discount_amount or self.discount_amount <= 0:
                errors['discount_amount'] = (
                    'Informe um valor de desconto maior que zero.'
                )
            if self.free_days is not None:
                errors['free_days'] = (
                    'Cupom de desconto não concede dias gratuitos.'
                )
            if self.discount_percent is not None:
                errors['discount_percent'] = (
                    'Escolha desconto percentual ou em valor, não os dois.'
                )

        if (
            self.starts_at
            and self.expires_at
            and self.expires_at <= self.starts_at
        ):
            errors['expires_at'] = (
                'O fim da validade deve ser depois do início.'
            )

        if self.max_redemptions is not None and self.max_redemptions < 1:
            errors['max_redemptions'] = (
                'O limite de usos deve ser pelo menos 1.'
            )

        if errors:
            raise ValidationError(errors)

    @property
    def is_discount(self):
        return self.kind in {
            self.KIND_DISCOUNT_PERCENT,
            self.KIND_DISCOUNT_AMOUNT,
        }

    def discount_for(self, amount):
        """Discount in BRL for ``amount``, keeping at least R$ 0,01 payable.

        The provider checkout cannot charge zero, so a 100% coupon (or a
        fixed discount above the price) leaves a one-cent charge instead of
        breaking the Pix flow.
        """
        from decimal import Decimal, ROUND_HALF_UP

        amount = Decimal(amount)
        if self.kind == self.KIND_DISCOUNT_PERCENT:
            discount = (
                amount * Decimal(self.discount_percent) / Decimal(100)
            )
        elif self.kind == self.KIND_DISCOUNT_AMOUNT:
            discount = Decimal(self.discount_amount)
        else:
            discount = Decimal('0')

        discount = discount.quantize(
            Decimal('0.01'),
            rounding=ROUND_HALF_UP,
        )
        max_discount = max(amount - Decimal('0.01'), Decimal('0'))
        return min(discount, max_discount)

    def __str__(self):
        return f'{self.code} ({self.get_kind_display()})'


class CouponRedemption(models.Model):
    """One account redeeming one coupon, once.

    Identity is the professional profile when known, otherwise the checkout
    e-mail, so a guest who pays with a coupon cannot redeem it again after
    creating the account with the same e-mail.
    """

    coupon = models.ForeignKey(
        Coupon,
        on_delete=models.PROTECT,
        related_name='redemptions',
        verbose_name='Cupom',
    )
    professional = models.ForeignKey(
        'appointments.ProfessionalProfile',
        on_delete=models.PROTECT,
        related_name='coupon_redemptions',
        null=True,
        blank=True,
        verbose_name='Profissional',
    )
    customer_email = models.EmailField(
        max_length=254,
        blank=True,
        default='',
        verbose_name='E-mail',
    )
    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.PROTECT,
        related_name='coupon_redemptions',
        null=True,
        blank=True,
        verbose_name='Assinatura',
    )
    discount_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        verbose_name='Desconto aplicado (R$)',
    )
    free_days_granted = models.PositiveSmallIntegerField(
        default=0,
        verbose_name='Dias gratuitos concedidos',
    )
    redeemed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'billing_couponredemption'
        ordering = ['-redeemed_at']
        verbose_name = 'Uso de cupom'
        verbose_name_plural = 'Usos de cupom'
        constraints = [
            models.UniqueConstraint(
                fields=['coupon', 'professional'],
                condition=Q(professional__isnull=False),
                name='unique_coupon_per_professional',
            ),
            models.UniqueConstraint(
                fields=['coupon', 'customer_email'],
                condition=~Q(customer_email=''),
                name='unique_coupon_per_email',
            ),
            models.UniqueConstraint(
                fields=['subscription'],
                condition=Q(subscription__isnull=False),
                name='unique_coupon_per_subscription',
            ),
        ]

    def save(self, *args, **kwargs):
        self.customer_email = (self.customer_email or '').strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        who = self.professional or self.customer_email
        return f'{self.coupon.code} - {who}'
