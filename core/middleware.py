from django.conf import settings
from django.shortcuts import render


class MaintenanceModeMiddleware:
    """Exibe página de manutenção quando MAINTENANCE_MODE está ligado.

    Admin, arquivos estáticos, health checks e webhooks continuam
    acessíveis para operação e integrações não quebrarem. Usuários
    staff autenticados também passam, para validar o site antes de
    reabrir ao público.
    """

    exempt_prefixes = (
        "/admin/",
        "/static/",
        "/health/",
        "/healthz/",
        "/api/webhooks/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, "MAINTENANCE_MODE", False):
            return self.get_response(request)

        if request.path.startswith(self.exempt_prefixes):
            return self.get_response(request)

        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated and user.is_staff:
            return self.get_response(request)

        response = render(request, "maintenance.html", status=503)
        response["Retry-After"] = "3600"
        response["Cache-Control"] = "no-store"
        return response


class SecurityHeadersMiddleware:
    """Adiciona CSP report-only e Permissions-Policy (SEC-03).

    Os demais headers (HSTS, nosniff, referrer, frame) sao emitidos
    pelo SecurityMiddleware/XFrameOptionsMiddleware via settings.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        csp = getattr(settings, "CSP_REPORT_ONLY", "")
        if csp and "Content-Security-Policy-Report-Only" not in response:
            response["Content-Security-Policy-Report-Only"] = csp
        permissions = getattr(settings, "PERMISSIONS_POLICY", "")
        if permissions and "Permissions-Policy" not in response:
            response["Permissions-Policy"] = permissions
        return response
