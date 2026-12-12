# =============================================================================
# === backend/apps/organizations/tests/test_stock_alert_settings.py ===
# =============================================================================
"""
12 Dec 2026 — Pengaturan -> Peringatan Stok: the shop's number for each
stock-alert tier (Organization.stock_alert_mahal / _sedang / _cepat_habis),
read and saved through GET/PATCH /api/organizations/mine/.
"""
from decimal import Decimal

from apps.authentication.models import CustomUser
from rest_framework import status
from rest_framework.test import APITestCase

from ..models import Organization, OrganizationMembership

URL = "/api/organizations/mine/"


class StockAlertSettingsTests(APITestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="CV. Arya Motor Peringatan")
        self.owner = CustomUser.objects.create_user(
            email="owner.peringatan@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role="owner", is_active=True,
        )
        self.staff = CustomUser.objects.create_user(
            email="staff.peringatan@test.id", password="pass12345!", full_name="SA Staff",
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.staff, role="member", is_active=True,
        )

    def test_a_new_shop_starts_with_mades_numbers(self):
        self.assertEqual(
            (self.org.stock_alert_mahal, self.org.stock_alert_sedang, self.org.stock_alert_cepat_habis),
            (Decimal("0"), Decimal("2"), Decimal("5")),
        )

    def test_get_returns_the_numbers(self):
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(URL).data["organization"]
        self.assertEqual(
            (data["stock_alert_mahal"], data["stock_alert_sedang"], data["stock_alert_cepat_habis"]),
            ("0.00", "2.00", "5.00"),
        )

    def test_owner_can_change_them(self):
        self.client.force_authenticate(user=self.owner)
        resp = self.client.patch(
            URL, {"stock_alert_sedang": "3", "stock_alert_cepat_habis": "7.5"}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["organization"]["stock_alert_cepat_habis"], "7.50")
        self.org.refresh_from_db()
        self.assertEqual(self.org.stock_alert_sedang, Decimal("3"))
        self.assertEqual(self.org.stock_alert_cepat_habis, Decimal("7.5"))
        self.assertEqual(self.org.stock_alert_mahal, Decimal("0"))   # untouched

    def test_a_negative_number_is_refused(self):
        self.client.force_authenticate(user=self.owner)
        resp = self.client.patch(URL, {"stock_alert_mahal": "-1"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.org.refresh_from_db()
        self.assertEqual(self.org.stock_alert_mahal, Decimal("0"))

    def test_staff_cannot_change_them(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.patch(URL, {"stock_alert_sedang": "9"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.org.refresh_from_db()
        self.assertEqual(self.org.stock_alert_sedang, Decimal("2"))
