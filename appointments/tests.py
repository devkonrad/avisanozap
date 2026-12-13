from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from appointments.models import (
    Appointment,
    ProfessionalProfile,
    ReminderTestConfiguration,
    WhatsAppReminder,
)
from appointments.tasks import (
    process_pending_reminders,
    send_reminder_test_message,
)
from billing.models import BillingSettings, FreeTrial, Subscription


class SignUpSubscriptionTests(TestCase):
    def setUp(self):
        self.signup_url = reverse("accounts:signup")

    def signup_data(self, email="customer@example.com"):
        return {
            "username": "newcustomer",
            "first_name": "New Customer",
            "email": email,
            "whatsapp_number": "11999999999",
            "slug": "new-customer",
            "password1": "SafeTestPassword123!",
            "password2": "SafeTestPassword123!",
        }

    def create_subscription(
        self,
        *,
        email="customer@example.com",
        status=Subscription.STATUS_ACTIVE,
        professional=None,
    ):
        return Subscription.objects.create(
            customer_email=email,
            plan=Subscription.PLAN_PIX,
            status=status,
            amount=Decimal("29.90"),
            professional=professional,
        )

    def test_active_subscription_is_linked_after_signup(self):
        subscription = self.create_subscription()

        response = self.client.post(
            self.signup_url,
            {
                **self.signup_data(),
                "subscription": str(subscription.pk),
            },
        )

        self.assertRedirects(
            response,
            reverse("appointments_dashboard"),
            fetch_redirect_response=False,
        )

        user = User.objects.get(username="newcustomer")
        profile = ProfessionalProfile.objects.get(user=user)

        subscription.refresh_from_db()

        self.assertEqual(subscription.professional, profile)
        self.assertEqual(profile.user.email, subscription.customer_email)
        self.assertIn("_auth_user_id", self.client.session)

    def test_pending_subscription_does_not_allow_signup(self):
        subscription = self.create_subscription(
            status=Subscription.STATUS_PENDING,
        )

        response = self.client.post(
            self.signup_url,
            {
                **self.signup_data(),
                "subscription": str(subscription.pk),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="newcustomer").exists()
        )

        subscription.refresh_from_db()
        self.assertIsNone(subscription.professional)

    def test_different_email_does_not_allow_subscription_link(self):
        subscription = self.create_subscription()

        response = self.client.post(
            self.signup_url,
            {
                **self.signup_data(email="other@example.com"),
                "subscription": str(subscription.pk),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="newcustomer").exists()
        )

        subscription.refresh_from_db()
        self.assertIsNone(subscription.professional)

    def test_already_linked_subscription_cannot_be_reused(self):
        existing_user = User.objects.create_user(
            username="existingcustomer",
            email="existing@example.com",
            password="SafeTestPassword123!",
        )
        existing_profile = ProfessionalProfile.objects.create(
            user=existing_user,
            whatsapp_number="11988888888",
            slug="existing-customer",
        )
        subscription = self.create_subscription(
            professional=existing_profile,
        )

        response = self.client.post(
            self.signup_url,
            {
                **self.signup_data(),
                "subscription": str(subscription.pk),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(
            User.objects.filter(username="newcustomer").exists()
        )

        subscription.refresh_from_db()
        self.assertEqual(subscription.professional, existing_profile)


    def test_signup_without_subscription_creates_15_day_trial(self):
        response = self.client.post(
            self.signup_url,
            self.signup_data(),
        )

        self.assertRedirects(
            response,
            reverse("appointments_dashboard"),
            fetch_redirect_response=False,
        )

        user = User.objects.get(username="newcustomer")
        profile = ProfessionalProfile.objects.get(user=user)
        trial = FreeTrial.objects.get(professional=profile)

        self.assertEqual(trial.status, FreeTrial.STATUS_ACTIVE)
        self.assertLessEqual(
            trial.expires_at - trial.started_at,
            timedelta(days=15),
        )
        self.assertGreater(
            trial.expires_at - trial.started_at,
            timedelta(days=14, hours=23),
        )
        self.assertIn("_auth_user_id", self.client.session)


    def test_signup_does_not_create_trial_when_disabled(self):
        BillingSettings.objects.create(
            trial_enabled=False,
            trial_duration_days=15,
        )

        response = self.client.post(
            self.signup_url,
            self.signup_data(),
        )

        self.assertRedirects(
            response,
            reverse("appointments_dashboard"),
            fetch_redirect_response=False,
        )

        user = User.objects.get(username="newcustomer")
        profile = ProfessionalProfile.objects.get(user=user)

        self.assertFalse(
            FreeTrial.objects.filter(professional=profile).exists()
        )

class ReminderTestConfigurationTaskTests(TestCase):
    def setUp(self):
        self.configuration = ReminderTestConfiguration.objects.create(
            enabled=True,
            destination_phone="11999999999",
            interval_minutes=15,
        )

    @patch("appointments.tasks.send_whatsapp_message", return_value=True)
    def test_sends_test_message_when_enabled_and_due(self, send_message):
        result = send_reminder_test_message()

        self.configuration.refresh_from_db()

        self.assertEqual(result, "Test message sent successfully.")
        send_message.assert_called_once()
        self.assertEqual(
            send_message.call_args.kwargs["number"],
            "11999999999",
        )
        self.assertIn(
            "Teste de lembretes do AvisanoZap",
            send_message.call_args.kwargs["text"],
        )
        self.assertIsNotNone(self.configuration.last_attempt_at)
        self.assertIsNotNone(self.configuration.last_success_at)
        self.assertEqual(
            self.configuration.last_result,
            "Mensagem de teste enviada com sucesso.",
        )

    @patch("appointments.tasks.send_whatsapp_message")
    def test_does_not_send_when_disabled(self, send_message):
        self.configuration.enabled = False
        self.configuration.save(update_fields=["enabled"])

        result = send_reminder_test_message()

        self.assertEqual(result, "Periodic reminder test is disabled.")
        send_message.assert_not_called()

    @patch("appointments.tasks.send_whatsapp_message")
    def test_waits_until_configured_interval_has_elapsed(self, send_message):
        self.configuration.last_attempt_at = (
            timezone.now() - timedelta(minutes=5)
        )
        self.configuration.save(update_fields=["last_attempt_at"])

        result = send_reminder_test_message()

        self.assertEqual(result, "Periodic reminder test is not due yet.")
        send_message.assert_not_called()

    @patch("appointments.tasks.send_whatsapp_message", return_value=False)
    def test_records_failed_test_message(self, send_message):
        result = send_reminder_test_message()

        self.configuration.refresh_from_db()

        self.assertEqual(result, "Test message failed.")
        send_message.assert_called_once()
        self.assertIsNotNone(self.configuration.last_attempt_at)
        self.assertIsNone(self.configuration.last_success_at)
        self.assertIn("Falha no envio", self.configuration.last_result)

    @patch("appointments.tasks.send_whatsapp_message")
    def test_does_not_send_without_destination(self, send_message):
        self.configuration.destination_phone = ""
        self.configuration.save(update_fields=["destination_phone"])

        result = send_reminder_test_message()

        self.configuration.refresh_from_db()

        self.assertIn("WhatsApp de destino", result)
        self.assertEqual(self.configuration.last_result, result)
        send_message.assert_not_called()


class ProcessPendingRemindersTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            username="reminderprofessional",
            email="professional@example.com",
            password="SafeTestPassword123!",
        )
        self.professional = ProfessionalProfile.objects.create(
            user=user,
            whatsapp_number="11988888888",
            slug="reminder-professional",
        )
        now = timezone.now()
        self.appointment = Appointment.objects.create(
            professional=self.professional,
            client_name="Test Client",
            client_whatsapp="11999999999",
            start_datetime=now + timedelta(hours=2),
            end_datetime=now + timedelta(hours=2, minutes=30),
            status=Appointment.STATUS_CONFIRMED,
        )
        self.reminder = WhatsAppReminder.objects.create(
            appointment=self.appointment,
            scheduled_for=now - timedelta(minutes=1),
            reminder_type="2H",
            status="PENDING",
        )

    @patch("appointments.tasks.send_whatsapp_message_detailed", return_value=(True, ""))
    def test_sends_due_reminder_and_marks_it_sent(self, send_message):
        process_pending_reminders()

        self.reminder.refresh_from_db()

        self.assertEqual(self.reminder.status, "SENT")
        self.assertIsNotNone(self.reminder.sent_at)
        send_message.assert_called_once_with(
            number=self.appointment.client_whatsapp,
            text=send_message.call_args.kwargs["text"],
            professional=self.professional,
        )
        self.assertIn(
            "Test Client",
            send_message.call_args.kwargs["text"],
        )

    @patch("appointments.tasks.send_whatsapp_message_detailed", return_value=(False, "whatsapp_not_connected"))
    def test_marks_reminder_failed_when_send_fails(self, send_message):
        process_pending_reminders()

        self.reminder.refresh_from_db()

        self.assertEqual(self.reminder.status, "FAILED")
        self.assertIsNone(self.reminder.sent_at)
        self.assertIsNotNone(self.reminder.last_attempt_at)
        self.assertEqual(
            self.reminder.failure_reason, "whatsapp_not_connected"
        )
        send_message.assert_called_once()

    @patch("appointments.tasks.send_whatsapp_message_detailed")
    def test_does_not_send_reminder_before_scheduled_time(self, send_message):
        self.reminder.scheduled_for = timezone.now() + timedelta(minutes=10)
        self.reminder.save(update_fields=["scheduled_for"])

        process_pending_reminders()

        self.reminder.refresh_from_db()

        self.assertEqual(self.reminder.status, "PENDING")
        send_message.assert_not_called()


class ActivationTrialTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="barbearia",
            email="barbearia@example.com",
            password="SafeTestPassword123!",
            first_name="Barbearia Teste",
        )
        self.profile = ProfessionalProfile.objects.create(
            user=self.user,
            whatsapp_number="11999999999",
            slug="barbearia-teste",
        )
        now = timezone.now()
        FreeTrial.objects.create(
            professional=self.profile,
            status=FreeTrial.STATUS_ACTIVE,
            started_at=now,
            expires_at=now + timedelta(days=15),
        )
        self.client.force_login(self.user)

    def test_service_price_accepts_brazilian_comma(self):
        from appointments.forms import ServiceForm

        for raw, expected in [
            ("45,50", Decimal("45.50")),
            ("45.50", Decimal("45.50")),
            ("1.234,56", Decimal("1234.56")),
        ]:
            form = ServiceForm(
                data={
                    "name": "Corte",
                    "duration_minutes": 40,
                    "price": raw,
                    "is_active": True,
                }
            )
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["price"], expected)

    def test_dashboard_shows_public_link_trial_and_checklist(self):
        response = self.client.get(reverse("appointments_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "/barbearia-teste/")
        self.assertContains(response, "Copiar link")
        self.assertContains(response, "Ver página")
        self.assertContains(response, "período gratuito")
        self.assertContains(response, "R$ 19,90 por 30 dias via Pix")
        self.assertContains(response, "Primeiros passos")
        self.assertContains(response, "Crie seu primeiro serviço")

    def test_dashboard_filter_uses_native_date_selector(self):
        response = self.client.get(
            reverse("appointments_dashboard"),
            {"date_from": "2026-12-01", "date_to": "2026-12-31"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'type="date"')
        self.assertContains(response, 'value="2026-12-01"')
        self.assertNotContains(response, 'placeholder="dd/mm/aaaa"')


class ResidueFixesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="residuos",
            email="residuos@example.com",
            password="SafeTestPassword123!",
            first_name="Barbearia Resíduos",
        )
        self.profile = ProfessionalProfile.objects.create(
            user=self.user,
            whatsapp_number="11999999999",
            slug="barbearia-residuos",
        )
        now = timezone.now()
        FreeTrial.objects.create(
            professional=self.profile,
            status=FreeTrial.STATUS_ACTIVE,
            started_at=now,
            expires_at=now + timedelta(days=15),
        )
        from appointments.models import Service

        self.service = Service.objects.create(
            professional=self.profile,
            name="Corte de cabelo",
            duration_minutes=40,
            price=Decimal("45.50"),
        )

    def test_service_label_uses_brazilian_price(self):
        self.assertEqual(
            str(self.service),
            "Corte de cabelo - R$ 45,50",
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("appointment_create"))
        self.assertContains(response, "R$ 45,50")
        self.assertNotContains(response, "R$ 45.50")

    def test_public_page_uses_native_datetime_selector(self):
        response = self.client.get(
            reverse(
                "public_schedule",
                kwargs={"slug": self.profile.slug},
            )
        )
        self.assertContains(response, 'type="datetime-local"')
        self.assertNotContains(response, 'placeholder="dd/mm/aaaa hh:mm"')
        self.assertNotContains(
            response,
            "Use o formato dd/mm/aaaa hh:mm",
        )

    def test_dashboard_form_uses_native_selector_and_rejects_past(self):
        from appointments.forms import DashboardAppointmentForm

        self.client.force_login(self.user)
        response = self.client.get(reverse("appointment_create"))
        self.assertContains(response, 'type="datetime-local"')
        self.assertNotContains(response, 'placeholder="dd/mm/aaaa hh:mm"')

        past = (timezone.now() - timedelta(days=1)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        form = DashboardAppointmentForm(
            data={
                "client_name": "Cliente",
                "client_whatsapp": "11999999999",
                "service": str(self.service.id),
                "start_datetime": past,
            },
            professional=self.profile,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("start_datetime", form.errors)

        free_text = DashboardAppointmentForm(
            data={
                "client_name": "Cliente",
                "client_whatsapp": "11999999999",
                "service": str(self.service.id),
                "start_datetime": "amanhã de manhã",
            },
            professional=self.profile,
        )
        self.assertFalse(free_text.is_valid())
        self.assertIn("start_datetime", free_text.errors)

    def test_api_accepts_selector_iso_and_rejects_free_text(self):
        from pydantic import ValidationError

        from appointments.schemas import AppointmentCreateSchema

        base = {
            "professional_id": str(self.profile.id),
            "service_id": str(self.service.id),
            "client_name": "Cliente",
            "client_whatsapp": "11999999999",
        }
        iso = AppointmentCreateSchema(
            **base, start_datetime="2026-12-25T14:30"
        )
        self.assertEqual(
            iso.start_datetime.strftime("%Y-%m-%d %H:%M"),
            "2026-12-25 14:30",
        )
        with self.assertRaises(ValidationError):
            AppointmentCreateSchema(
                **base, start_datetime="amanhã de manhã"
            )

    @override_settings(DEBUG=False)
    def test_public_link_is_https_behind_proxy(self):
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("appointments_dashboard"),
            HTTP_X_FORWARDED_PROTO="https",
            HTTP_X_FORWARDED_HOST="www.avisanozap.com.br",
        )
        self.assertContains(
            response,
            "https://www.avisanozap.com.br/barbearia-residuos/",
        )
        self.assertNotContains(
            response,
            "http://www.avisanozap.com.br/barbearia-residuos/",
        )


class ReminderPreviewAndTestTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="lembrete",
            email="lembrete@example.com",
            password="SafeTestPassword123!",
            first_name="Barbearia Lembrete",
        )
        self.profile = ProfessionalProfile.objects.create(
            user=self.user,
            whatsapp_number="11999999999",
            slug="barbearia-lembrete",
        )
        now = timezone.now()
        FreeTrial.objects.create(
            professional=self.profile,
            status=FreeTrial.STATUS_ACTIVE,
            started_at=now,
            expires_at=now + timedelta(days=15),
        )
        self.client.force_login(self.user)

    def test_dashboard_shows_reminder_preview_and_test_button(self):
        response = self.client.get(reverse("appointments_dashboard"))
        self.assertContains(response, "Como seu cliente recebe o lembrete")
        self.assertContains(response, "Olá, Maria!")
        self.assertContains(response, "Corte de cabelo")
        self.assertContains(response, "https://wa.me/5511999999999")
        self.assertContains(
            response, "Testar lembrete no meu WhatsApp"
        )

    @patch("appointments.views.send_whatsapp_message", return_value=True)
    def test_sends_real_test_to_professional_whatsapp(self, send_message):
        response = self.client.post(
            reverse("send_test_reminder"), follow=True
        )
        self.assertContains(response, "Teste enviado!")
        send_message.assert_called_once()
        self.assertEqual(
            send_message.call_args.kwargs["number"], "11999999999"
        )
        self.assertIn(
            "Teste do AvisanoZap",
            send_message.call_args.kwargs["text"],
        )
        self.assertIn(
            "Olá, Maria!", send_message.call_args.kwargs["text"]
        )
        self.profile.refresh_from_db()
        self.assertIsNotNone(
            self.profile.reminder_test_last_attempt_at
        )

    @patch("appointments.views.send_whatsapp_message", return_value=True)
    def test_rate_limit_blocks_second_test(self, send_message):
        self.client.post(reverse("send_test_reminder"))
        response = self.client.post(
            reverse("send_test_reminder"), follow=True
        )
        self.assertContains(response, "já pediu um teste há pouco")
        send_message.assert_called_once()

    @patch("appointments.views.send_whatsapp_message", return_value=False)
    def test_failure_shows_clear_feedback(self, send_message):
        response = self.client.post(
            reverse("send_test_reminder"), follow=True
        )
        self.assertContains(
            response, "Não conseguimos enviar o teste agora"
        )

    def test_test_requires_login_and_post(self):
        self.client.logout()
        response = self.client.post(reverse("send_test_reminder"))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.user)
        response = self.client.get(reverse("send_test_reminder"))
        self.assertEqual(response.status_code, 405)


class ReminderStatusDashboardTests(TestCase):
    def test_dashboard_shows_reminder_statuses_per_appointment(self):
        user = User.objects.create_user(
            username="statuslembrete",
            password="SafeTestPassword123!",
        )
        profile = ProfessionalProfile.objects.create(
            user=user,
            whatsapp_number="11999999999",
            slug="status-lembrete",
        )
        now = timezone.now()
        FreeTrial.objects.create(
            professional=profile,
            status=FreeTrial.STATUS_ACTIVE,
            started_at=now,
            expires_at=now + timedelta(days=15),
        )
        appointment = Appointment.objects.create(
            professional=profile,
            client_name="Cliente Status",
            client_whatsapp="11988887777",
            start_datetime=now + timedelta(days=1),
            end_datetime=now + timedelta(days=1, minutes=40),
            status=Appointment.STATUS_CONFIRMED,
        )
        WhatsAppReminder.objects.create(
            appointment=appointment,
            scheduled_for=now + timedelta(hours=1),
            reminder_type="24H",
            status="PENDING",
        )
        WhatsAppReminder.objects.create(
            appointment=appointment,
            scheduled_for=now - timedelta(hours=2),
            reminder_type="IMMEDIATE",
            status="SENT",
            sent_at=now - timedelta(hours=2),
            last_attempt_at=now - timedelta(hours=2),
        )
        WhatsAppReminder.objects.create(
            appointment=appointment,
            scheduled_for=now - timedelta(hours=1),
            reminder_type="12H",
            status="FAILED",
            last_attempt_at=now - timedelta(hours=1),
        )
        self.client.force_login(user)
        response = self.client.get(reverse("appointments_dashboard"))
        self.assertContains(response, "Confirmado")
        self.assertContains(response, "Lembrete 24h: Agendado")
        self.assertContains(response, "Confirmação Imediata: Enviado")
        self.assertContains(response, "Lembrete 12h: Falhou")


class LandingReminderExplanationTests(TestCase):
    def test_landing_explains_reminder_times_and_sender(self):
        response = self.client.get(reverse("home"))

        self.assertContains(response, "24, 12 e 6 horas")
        self.assertContains(
            response,
            "número do AvisanoZap, não do seu WhatsApp",
        )
        self.assertContains(
            response,
            "identificam seu negócio e trazem um link",
        )

    @patch("appointments.api.send_appointment_notifications.delay")
    def test_public_booking_schedules_all_future_reminders(
        self,
        _mock_delay,
    ):
        from appointments.models import Service

        user = User.objects.create_user(
            username="landinglembrete",
            password="SafeTestPassword123!",
        )
        profile = ProfessionalProfile.objects.create(
            user=user,
            whatsapp_number="11999999999",
            slug="landing-lembrete",
        )
        service = Service.objects.create(
            professional=profile,
            name="Corte de cabelo",
            duration_minutes=40,
            price=Decimal("45.50"),
        )
        start = timezone.now() + timedelta(days=2)

        response = self.client.post(
            "/api/appointments",
            data={
                "professional_id": str(profile.id),
                "service_id": str(service.id),
                "client_name": "Cliente",
                "client_whatsapp": "11988887777",
                "start_datetime": start.isoformat(),
            },
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        appointment = Appointment.objects.get(professional=profile)
        reminders = appointment.reminders.order_by("scheduled_for")
        self.assertEqual(
            list(reminders.values_list("reminder_type", flat=True)),
            ["24H", "12H", "6H"],
        )
        self.assertEqual(
            list(reminders.values_list("scheduled_for", flat=True)),
            [
                appointment.start_datetime - timedelta(hours=24),
                appointment.start_datetime - timedelta(hours=12),
                appointment.start_datetime - timedelta(hours=6),
            ],
        )
