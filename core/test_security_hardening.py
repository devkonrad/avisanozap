from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from core.middleware import SecurityHeadersMiddleware
from core.rate_limit import rate_limit


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    },
    RATE_LIMIT_TRUST_X_FORWARDED_FOR=False,
)
class RateLimitTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    def test_blocks_after_limit_and_sets_retry_after(self):
        @rate_limit("login-test", limit=2, window_seconds=300)
        def view(request):
            return HttpResponse("ok")

        for _ in range(2):
            request = self.factory.post(
                "/accounts/login/",
                {"username": "user@example.com"},
                REMOTE_ADDR="203.0.113.10",
            )
            self.assertEqual(view(request).status_code, 200)

        request = self.factory.post(
            "/accounts/login/",
            {"username": "user@example.com"},
            REMOTE_ADDR="203.0.113.10",
        )
        response = view(request)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "300")

    def test_get_is_not_limited(self):
        @rate_limit("login-test", limit=1, window_seconds=300)
        def view(request):
            return HttpResponse("ok")

        for _ in range(3):
            request = self.factory.get("/accounts/login/")
            self.assertEqual(view(request).status_code, 200)


class SecurityHeadersTests(SimpleTestCase):
    def test_adds_csp_report_only_and_permissions_policy(self):
        middleware = SecurityHeadersMiddleware(
            lambda request: HttpResponse("ok")
        )
        response = middleware(RequestFactory().get("/"))
        self.assertIn(
            "default-src 'self'",
            response["Content-Security-Policy-Report-Only"],
        )
        self.assertIn("camera=()", response["Permissions-Policy"])


class ProductionConfigTests(SimpleTestCase):
    def test_compose_does_not_publish_internal_ports(self):
        compose = (
            Path(settings.BASE_DIR) / "docker-compose.prod.yml"
        ).read_text()
        self.assertNotIn('"8000:8000"', compose)
        self.assertNotIn('"8090:8080"', compose)
        self.assertNotIn("137.184.76.142", compose)
        self.assertIn('"80:80"', compose)
        self.assertIn('"443:443"', compose)

    def test_dockerignore_excludes_secrets_and_git(self):
        dockerignore = (
            Path(settings.BASE_DIR) / ".dockerignore"
        ).read_text()
        self.assertIn(".env", dockerignore)
        self.assertIn(".git", dockerignore)

    def test_secure_cookie_settings_when_not_debug(self):
        if settings.DEBUG:
            self.skipTest("cookies seguros sao desligados em DEBUG")
        self.assertTrue(settings.SESSION_COOKIE_SECURE)
        self.assertTrue(settings.CSRF_COOKIE_SECURE)
        self.assertGreater(settings.SECURE_HSTS_SECONDS, 0)
