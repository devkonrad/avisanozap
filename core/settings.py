import os
from pathlib import Path
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ["SECRET_KEY"]

DEBUG = os.getenv("DEBUG", "0").lower() in ("1", "true", "yes")

# Página de manutenção: ligue com MAINTENANCE_MODE=1 no .env e
# reinicie o serviço web. Desligue com MAINTENANCE_MODE=0 (ou
# removendo a variável) e reinicie novamente.
MAINTENANCE_MODE = os.getenv(
    "MAINTENANCE_MODE",
    "0",
).lower() in ("1", "true", "yes")

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]

# Atrás do Caddy (proxy reverso que termina o TLS), confiar no
# X-Forwarded-Proto para request.is_secure()/build_absolute_uri()
# gerarem https:// em produção. Em dev sem proxy, o header não vem
# e nada muda.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# SEC-03: endurecimento HTTPS. Em desenvolvimento (DEBUG=1) os cookies
# seguros ficam desligados para nao quebrar http://localhost. Em
# producao o Caddy termina TLS e a porta do Django nao e publica.
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# HSTS conservador inicial (1 dia, sem subdominios/preload). Aumentar
# apos validar HTTPS em todos os hosts/subdominios usados.
SECURE_HSTS_SECONDS = 0 if DEBUG else int(
    os.getenv("SECURE_HSTS_SECONDS", "86400")
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
# CSP comeca em report-only para nao quebrar GTM/CDN/checkout.
# Promover para enforcement apos revisar violacoes reais.
CSP_REPORT_ONLY = os.getenv(
    "CSP_REPORT_ONLY",
    (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com https://cdn.tailwindcss.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: https:; "
        "connect-src 'self' https://www.google-analytics.com https://www.googletagmanager.com; "
        "frame-src https://www.googletagmanager.com; "
        "object-src 'none'; base-uri 'self'; form-action 'self' https:; "
        "frame-ancestors 'none'"
    ),
)
PERMISSIONS_POLICY = (
    "camera=(), microphone=(), geolocation=(), payment=(self)"
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "appointments",
    "billing",
    "prospects",
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'core.middleware.MaintenanceModeMiddleware',
    'core.middleware.SecurityHeadersMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('POSTGRES_DB', 'saas_db'),
        'USER': os.environ.get('POSTGRES_USER', 'saas_user'),
        'PASSWORD': os.environ.get('POSTGRES_PASSWORD', 'saas_pass'),
        'HOST': os.environ.get('POSTGRES_HOST', 'db'),
        'PORT': '5432',
    }
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

# Celery and Redis settings
CELERY_BROKER_URL = os.environ.get(
    "CELERY_BROKER_URL",
    "redis://redis:6379/0",
)
CELERY_RESULT_BACKEND = os.environ.get(
    "CELERY_RESULT_BACKEND",
    "redis://redis:6379/0",
)
CELERY_TIMEZONE = "America/Sao_Paulo"

# Cache compartilhado para rate limit (SEC-04). Usa Redis DB 2 por
# padrao, derivado do broker quando possivel, para funcionar entre
# workers do Gunicorn. Testes podem sobrescrever para LocMem.
def _default_cache_url():
    broker = CELERY_BROKER_URL.rstrip("/")
    if broker.endswith("/0"):
        return broker[:-2] + "/2"
    return "redis://redis:6379/2"

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": os.getenv("CACHE_URL", _default_cache_url()),
        "OPTIONS": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }
}
# Atras do Caddy, REMOTE_ADDR e o container do proxy. So confiar no
# X-Forwarded-For fora de DEBUG e com a porta do Django fechada
# externamente (SEC-01); pode ser desligado por ambiente.
RATE_LIMIT_TRUST_X_FORWARDED_FOR = os.getenv(
    "RATE_LIMIT_TRUST_X_FORWARDED_FOR",
    "0" if DEBUG else "1",
).lower() in ("1", "true", "yes")
CELERY_USE_TZ = True

DATE_FORMAT = "d/m/Y"
DATETIME_FORMAT = "d/m/Y H:i"
SHORT_DATE_FORMAT = "d/m/Y"
SHORT_DATETIME_FORMAT = "d/m/Y H:i"
TIME_FORMAT = "H:i"
DATE_INPUT_FORMATS = ["%d/%m/%Y", "%Y-%m-%d"]
DATETIME_INPUT_FORMATS = [
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%dT%H:%M",
]
DECIMAL_SEPARATOR = ","
THOUSAND_SEPARATOR = "."
USE_THOUSAND_SEPARATOR = True

# Celery Beat schedule
CELERY_BEAT_SCHEDULE = {
    "process-whatsapp-reminders-every-minute": {
        "task": "appointments.tasks.process_pending_reminders",
        "schedule": 60.0,
    },
    "periodic-whatsapp-reminder-test": {
        "task": "appointments.tasks.send_reminder_test_message",
        "schedule": 60.0,
    },
    "subscription-expiration-reminders-daily": {
        "task": "billing.reminder_tasks.find_subscriptions_near_expiration",
        "schedule": crontab(hour=10, minute=0),
    },
    "process-free-trials-hourly": {
        "task": "billing.trial_tasks.process_free_trials",
        "schedule": 3600.0,
    },
}

# Evolution API settings
EVOLUTION_API_URL = os.environ.get(
    "EVOLUTION_API_URL",
    "http://whatsapp_api:8080",
)
EVOLUTION_API_KEY = os.environ["EVOLUTION_API_KEY"]
EVOLUTION_WEBHOOK_TOKEN = os.environ["EVOLUTION_WEBHOOK_TOKEN"]
# Transição: só usar número central para mensagens do negócio se
# explicitamente ligado. Padrão: lembrete exige WhatsApp do cliente.
WHATSAPP_ALLOW_CENTRAL_FALLBACK = os.environ.get(
    "WHATSAPP_ALLOW_CENTRAL_FALLBACK", ""
).strip().lower() in {"1", "true", "yes"}
EVOLUTION_INSTANCE_NAME = os.environ.get(
    "EVOLUTION_INSTANCE_NAME",
    "avisanozap",
)

# Asaas Integration
ASAAS_BASE_URL = os.environ.get(
    'ASAAS_BASE_URL',
    'https://api-sandbox.asaas.com/v3',
).rstrip('/')

# Assas
ASAAS_API_KEY = os.environ.get('ASAAS_API_KEY', '')
ASAAS_WEBHOOK_TOKEN = os.environ.get('ASAAS_WEBHOOK_TOKEN', '')

# Mercado Pago
MERCADO_PAGO_ACCESS_TOKEN = os.environ.get(
    'MERCADO_PAGO_ACCESS_TOKEN',
    '',
)
MERCADO_PAGO_WEBHOOK_SECRET = os.environ.get(
    'MERCADO_PAGO_WEBHOOK_SECRET',
    '',
)

WHATSAPP_SUPPORT_PHONE = os.environ.get(
    "WHATSAPP_SUPPORT_PHONE",
    "",
)

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

LANGUAGE_CODE = "pt-br"

USE_I18N = True
USE_L10N = True

TIME_ZONE = "America/Sao_Paulo"
USE_TZ = True

DATE_FORMAT = "d/m/Y"
DATETIME_FORMAT = "d/m/Y H:i"
SHORT_DATE_FORMAT = "d/m/Y"
SHORT_DATETIME_FORMAT = "d/m/Y H:i"
TIME_FORMAT = "H:i"
DATE_INPUT_FORMATS = ["%d/%m/%Y", "%Y-%m-%d"]
DATETIME_INPUT_FORMATS = [
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%dT%H:%M",
]
DECIMAL_SEPARATOR = ","
THOUSAND_SEPARATOR = "."
USE_THOUSAND_SEPARATOR = True

# Email settings
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() in (
    "1",
    "true",
    "yes",
)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL",
    "AvisanoZap <no-reply@avisanozap.com.br>",
)
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))

SITE_URL = os.getenv(
    "SITE_URL",
    "http://localhost:8000",
).rstrip("/")

if EMAIL_HOST_USER and EMAIL_HOST_PASSWORD:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
elif DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


GA4_MEASUREMENT_ID = os.environ.get("GA4_MEASUREMENT_ID", "")
GA4_API_SECRET = os.environ.get("GA4_API_SECRET", "")
