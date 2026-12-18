"""Rate limit simples e compartilhado para fluxos publicos (SEC-04).

Usa o cache padrao do Django (Redis em producao), portanto o contador
vale entre workers. Se o cache estiver indisponivel, falha aberto para
nao derrubar login/cadastro/checkout legitimos; o evento deve ser
monitorado pela infraestrutura.
"""

import hashlib
import logging
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse

logger = logging.getLogger(__name__)

_IDENTIFIER_FIELDS = ("username", "email", "customer_email")


def _client_ip(request):
    if getattr(settings, "RATE_LIMIT_TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _identifier(request):
    for field in _IDENTIFIER_FIELDS:
        value = request.POST.get(field, "")
        if value:
            return value.strip().lower()
    return ""


def _key(scope, request):
    raw = f"{scope}|{_client_ip(request)}|{_identifier(request)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"rate-limit:{scope}:{digest}"


def rate_limit(scope, *, limit, window_seconds):
    """Limita POSTs por IP + identificador informado, sem enumerar contas."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.method != "POST":
                return view_func(request, *args, **kwargs)

            key = _key(scope, request)
            try:
                # add() so cria se nao existir; incr() e atomico no Redis.
                cache.add(key, 0, timeout=window_seconds)
                count = cache.incr(key)
            except Exception:
                logger.warning(
                    "Rate limit indisponivel para escopo %s; liberando request.",
                    scope,
                )
                return view_func(request, *args, **kwargs)

            if count > limit:
                logger.warning(
                    "Rate limit atingido para escopo %s.", scope
                )
                response = HttpResponse(
                    "Muitas tentativas. Aguarde alguns minutos e tente novamente.",
                    status=429,
                    content_type="text/plain; charset=utf-8",
                )
                response["Retry-After"] = str(window_seconds)
                return response

            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
