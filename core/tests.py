from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings


@override_settings(MAINTENANCE_MODE=True)
class MaintenanceModeTests(TestCase):
    def test_public_page_returns_friendly_503(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 503)
        self.assertContains(
            response,
            "Estamos em manutenção",
            status_code=503,
        )
        self.assertEqual(response["Retry-After"], "3600")

    def test_admin_remains_accessible(self):
        response = self.client.get("/admin/login/")

        self.assertEqual(response.status_code, 200)

    def test_staff_user_bypasses_maintenance(self):
        user = get_user_model().objects.create_user(
            username="staff",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(user)

        response = self.client.get("/dashboard/appointments/")

        self.assertNotEqual(response.status_code, 503)


@override_settings(MAINTENANCE_MODE=False)
class MaintenanceModeOffTests(TestCase):
    def test_home_is_not_blocked(self):
        response = self.client.get("/")

        self.assertNotEqual(response.status_code, 503)
