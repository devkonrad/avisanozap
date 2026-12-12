from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from appointments.services import get_evolution_connection_state


class Command(BaseCommand):
    help = "Check WhatsApp/Evolution configuration without sending a message."

    def handle(self, *args, **options):
        checks = [
            ("EVOLUTION_API_URL configured", bool(settings.EVOLUTION_API_URL)),
            ("EVOLUTION_API_KEY configured", bool(settings.EVOLUTION_API_KEY)),
            (
                "EVOLUTION_INSTANCE_NAME configured",
                bool(settings.EVOLUTION_INSTANCE_NAME),
            ),
            (
                "EVOLUTION_WEBHOOK_TOKEN configured",
                bool(settings.EVOLUTION_WEBHOOK_TOKEN),
            ),
            ("CELERY_BROKER_URL configured", bool(settings.CELERY_BROKER_URL)),
        ]
        failed = False
        for label, ok in checks:
            self.stdout.write(f"{'OK' if ok else 'MISSING'}: {label}")
            failed = failed or not ok

        connected, detail = get_evolution_connection_state()
        self.stdout.write(f"{'OK' if connected else 'FAILED'}: {detail}")
        if failed or not connected:
            raise CommandError("WhatsApp configuration check failed.")
        self.stdout.write(self.style.SUCCESS("WhatsApp configuration looks healthy."))
