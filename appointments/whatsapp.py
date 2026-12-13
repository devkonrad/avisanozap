"""Provider abstraction for per-business WhatsApp connections.

Short term: Evolution API (unofficial QR session per tenant).
Long term: WhatsApp Cloud API via Embedded Signup (issue #53) behind
the same interface. QR codes are transient secrets: never persisted
or logged here.
"""
import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class WhatsAppProviderError(Exception):
    pass


class EvolutionWhatsAppProvider:
    """Evolution API client scoped to one instance (tenant)."""

    def __init__(self):
        self.base_url = settings.EVOLUTION_API_URL.rstrip("/")
        self.api_key = settings.EVOLUTION_API_KEY

    def _request(self, method, path, **kwargs):
        if not self.api_key:
            raise WhatsAppProviderError("evolution_not_configured")
        try:
            response = requests.request(
                method,
                f"{self.base_url}{path}",
                headers={"apikey": self.api_key, "Content-Type": "application/json"},
                timeout=15,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise WhatsAppProviderError("evolution_unreachable") from exc
        if response.status_code == 404:
            return None
        if not response.ok:
            # Never log body: it may contain QR/session material.
            logger.error("Evolution %s %s -> HTTP %s", method, path.split("/")[1], response.status_code)
            raise WhatsAppProviderError(f"evolution_http_{response.status_code}")
        try:
            return response.json()
        except ValueError:
            return {}

    def create_instance(self, instance_name):
        return self._request("POST", "/instance/create", json={
            "instanceName": instance_name,
            "qrcode": True,
            "integration": "WHATSAPP-BAILEYS",
        })

    def connect(self, instance_name):
        """Return transient QR/pairing payload for the owner only."""
        data = self._request("GET", f"/instance/connect/{instance_name}")
        if data is None:
            data = self.create_instance(instance_name) or {}
            qr = data.get("qrcode") or {}
            return {"base64": qr.get("base64", ""), "pairingCode": qr.get("pairingCode", ""), "code": qr.get("code", "")}
        return {
            "base64": data.get("base64", ""),
            "pairingCode": data.get("pairingCode", ""),
            "code": data.get("code", ""),
        }

    def connection_state(self, instance_name):
        data = self._request("GET", f"/instance/connectionState/{instance_name}")
        if not data:
            return "close"
        instance = data.get("instance") or {}
        return instance.get("state") or data.get("state") or "close"

    def logout(self, instance_name):
        return self._request("DELETE", f"/instance/logout/{instance_name}")

    def send_text(self, instance_name, number, text):
        self._request("POST", f"/message/sendText/{instance_name}",
                      json={"number": number, "text": text})
        return True


def get_provider(connection=None):
    # Cloud Embedded Signup provider plugs in here later (issue #53).
    return EvolutionWhatsAppProvider()
