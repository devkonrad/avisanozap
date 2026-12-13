import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from appointments.models import (
    Appointment,
    ProfessionalProfile,
    WhatsAppConnection,
    WhatsAppReminder,
)
from appointments.services import send_whatsapp_message_detailed
from billing.models import FreeTrial


def make_business(username, slug):
    user = User.objects.create_user(
        username=username, email=f"{username}@example.com",
        password="SafeTestPassword123!",
    )
    profile = ProfessionalProfile.objects.create(
        user=user, whatsapp_number="11988888888", slug=slug,
    )
    FreeTrial.objects.create(
        professional=profile, status=FreeTrial.STATUS_ACTIVE,
        started_at=timezone.now(),
        expires_at=timezone.now() + timedelta(days=15),
    )
    return user, profile


class BusinessConnectionSendTests(TestCase):
    def setUp(self):
        _, self.profile = make_business("barbearia-a", "barbearia-a")

    def test_not_connected_fails_clearly_without_central_fallback(self):
        with patch(
            "appointments.whatsapp.EvolutionWhatsAppProvider.send_text"
        ) as send:
            sent, reason = send_whatsapp_message_detailed(
                "11999999999", "oi", professional=self.profile
            )
        self.assertFalse(sent)
        self.assertEqual(reason, "whatsapp_not_connected")
        send.assert_not_called()

    def test_connected_sends_via_own_instance(self):
        connection = WhatsAppConnection.for_professional(self.profile)
        connection.status = WhatsAppConnection.STATUS_CONNECTED
        connection.save()
        with patch(
            "appointments.whatsapp.EvolutionWhatsAppProvider.send_text",
            return_value=True,
        ) as send:
            sent, reason = send_whatsapp_message_detailed(
                "11999999999", "oi", professional=self.profile
            )
        self.assertTrue(sent)
        self.assertEqual(reason, "")
        send.assert_called_once_with(
            connection.instance_name, "5511999999999", "oi"
        )

    @override_settings(WHATSAPP_ALLOW_CENTRAL_FALLBACK=True)
    def test_central_fallback_only_with_explicit_flag(self):
        with patch(
            "appointments.whatsapp.EvolutionWhatsAppProvider.send_text",
            return_value=True,
        ) as send:
            sent, _ = send_whatsapp_message_detailed(
                "11999999999", "oi", professional=self.profile
            )
        self.assertTrue(sent)
        self.assertEqual(send.call_args.args[0], "avisanozap")


class WhatsAppPanelTests(TestCase):
    def setUp(self):
        self.user, self.profile = make_business("barbearia-b", "barbearia-b")
        self.client.force_login(self.user)

    def test_connect_returns_qr_and_marks_connecting(self):
        provider = MagicMock()
        provider.connect.return_value = {
            "base64": "QRDATA", "pairingCode": "1234",
        }
        with patch("appointments.whatsapp.get_provider", return_value=provider):
            # views import get_provider lazily from .whatsapp
            response = self.client.post(reverse("whatsapp_connect"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["qr_base64"], "QRDATA")
        connection = WhatsAppConnection.objects.get(professional=self.profile)
        self.assertEqual(connection.status, "CONNECTING")
        provider.connect.assert_called_once_with(connection.instance_name)

    def test_status_sync_and_disconnect(self):
        provider = MagicMock()
        provider.connection_state.return_value = "open"
        with patch("appointments.whatsapp.get_provider", return_value=provider):
            response = self.client.get(reverse("whatsapp_status"))
        self.assertTrue(response.json()["connected"])
        with patch("appointments.whatsapp.get_provider", return_value=provider):
            response = self.client.post(reverse("whatsapp_disconnect"))
        self.assertFalse(response.json()["connected"])
        provider.logout.assert_called_once()

    def test_panel_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("whatsapp_connection"))
        self.assertEqual(response.status_code, 302)


@override_settings(EVOLUTION_WEBHOOK_TOKEN="test-token")
class TenantWebhookTests(TestCase):
    def setUp(self):
        _, self.profile_a = make_business("tenant-a", "tenant-a")
        _, self.profile_b = make_business("tenant-b", "tenant-b")
        self.connection_a = WhatsAppConnection.for_professional(self.profile_a)
        now = timezone.now()
        self.appointment_b = Appointment.objects.create(
            professional=self.profile_b, client_name="Cliente",
            client_whatsapp="11999999999",
            start_datetime=now + timedelta(days=1),
            end_datetime=now + timedelta(days=1, minutes=30),
            status=Appointment.STATUS_PENDING_CONFIRMATION,
        )
        self.appointment_a = Appointment.objects.create(
            professional=self.profile_a, client_name="Cliente A",
            client_whatsapp="5511999999999",
            start_datetime=now + timedelta(days=1),
            end_datetime=now + timedelta(days=1, minutes=30),
            status=Appointment.STATUS_PENDING_CONFIRMATION,
        )

    def post_webhook(self, instance, text="SIM", from_me=False):
        payload = {
            "event": "messages.upsert",
            "instance": instance,
            "data": {
                "key": {
                    "remoteJid": "5511999999999@s.whatsapp.net",
                    "fromMe": from_me, "id": "msg1",
                },
                "message": {"conversation": text},
            },
        }
        return self.client.post(
            reverse("evolution_webhook"),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_X_WEBHOOK_TOKEN="test-token",
        )

    def test_reply_on_tenant_a_does_not_touch_tenant_b(self):
        with patch("appointments.views.send_whatsapp_message", return_value=True):
            response = self.post_webhook(self.connection_a.instance_name)
        self.assertEqual(response.status_code, 200)
        self.appointment_b.refresh_from_db()
        self.assertEqual(
            self.appointment_b.status,
            Appointment.STATUS_PENDING_CONFIRMATION,
        )

    def test_sim_from_client_number_confirms_own_tenant(self):
        with patch("appointments.views.send_whatsapp_message", return_value=True):
            response = self.post_webhook(self.connection_a.instance_name)
        self.assertEqual(response.status_code, 200)
        self.appointment_a.refresh_from_db()
        self.assertEqual(
            self.appointment_a.status,
            Appointment.STATUS_CONFIRMED,
        )

    def test_sim_from_own_number_from_me_is_ignored(self):
        # Testing with the business's own number: the reply arrives
        # as fromMe=True and must not confirm. Use another number
        # as the client to validate confirmation end to end.
        with patch("appointments.views.send_whatsapp_message", return_value=True):
            response = self.post_webhook(
                self.connection_a.instance_name, from_me=True
            )
        self.assertEqual(response.status_code, 200)
        self.appointment_a.refresh_from_db()
        self.assertEqual(
            self.appointment_a.status,
            Appointment.STATUS_PENDING_CONFIRMATION,
        )

    def test_sim_with_punctuation_and_legacy_phone_format(self):
        self.appointment_a.client_whatsapp = "11999999999"
        self.appointment_a.save(update_fields=["client_whatsapp"])
        with patch("appointments.views.send_whatsapp_message", return_value=True):
            response = self.post_webhook(
                self.connection_a.instance_name, text="Sim!"
            )
        self.assertEqual(response.status_code, 200)
        self.appointment_a.refresh_from_db()
        self.assertEqual(
            self.appointment_a.status,
            Appointment.STATUS_CONFIRMED,
        )

    def test_unknown_instance_ignored(self):
        response = self.post_webhook("instancia-desconhecida")
        self.assertEqual(response.status_code, 200)
        self.appointment_b.refresh_from_db()
        self.assertEqual(
            self.appointment_b.status,
            Appointment.STATUS_PENDING_CONFIRMATION,
        )
