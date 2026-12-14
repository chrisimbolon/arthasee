# =============================================================================
# === backend/apps/workorders/tests/test_action_items.py ===
# =============================================================================
"""
14 Dec 2026 — GET /api/dashboard/action-items/ ("Perlu tindakan Anda" on
Ringkasan + the Work Order badge). See apps/workorders/action_items.py.
"""
from datetime import timedelta
from decimal import Decimal

from apps.authentication.models import CustomUser
from apps.estimates.models import Estimate, EstimateLineItem
from apps.inventory.models import Part
from apps.organizations.models import Organization
from apps.service.models import Customer, Vehicle
from django.utils import timezone
from rest_framework import status

from ..models import Mechanic, WorkOrder
from .test_workorders import WorkOrderAPITestBase

URL = "/api/dashboard/action-items/"


class ActionItemsTests(WorkOrderAPITestBase):

    def _estimate(self, *lines, vehicle=None, org=None, status_="PENDING"):
        org = org or self.org
        estimate = Estimate.objects.create(organization=org, vehicle=vehicle or self.vehicle)
        for qty, price in lines:
            EstimateLineItem.objects.create(
                organization=org, estimate=estimate, kind="labor",
                description="Servis", quantity=Decimal(qty), unit_price=Decimal(price),
            )
        if status_ != "PENDING":
            Estimate.objects.filter(pk=estimate.pk).update(status=status_)
        return estimate

    def _work_order(self, status_, mechanic=None, org=None, vehicle=None):
        order = WorkOrder.objects.create(
            organization=org or self.org, vehicle=vehicle or self.vehicle, assigned_to=mechanic,
        )
        if status_ != "OPEN":
            order.status = status_
            order.save(update_fields=["status"])
        return order

    def get(self):
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        return resp.data

    # --- shape -----------------------------------------------------------

    def test_nothing_waiting(self):
        data = self.get()
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["estimates_pending"], {"count": 0, "results": []})
        self.assertEqual(data["work_orders_ready"], {"count": 0, "results": []})

    # --- estimates -------------------------------------------------------

    def test_pending_estimate_listed_with_its_total(self):
        estimate = self._estimate(("2", "150000"), ("1", "350000.50"))
        data = self.get()
        self.assertEqual(data["estimates_pending"]["count"], 1)
        row = data["estimates_pending"]["results"][0]
        self.assertEqual(row["id"], str(estimate.id))
        self.assertEqual(row["number"], estimate.number)
        self.assertEqual(row["total"], "650000.50")
        self.assertEqual(row["line_count"], 2)
        self.assertEqual(row["vehicle_plate"], "BP 1451 AA")
        self.assertEqual(row["vehicle_model"], "Mitsubishi Xtrada")
        self.assertEqual(row["customer_name"], "Brian Sira")
        self.assertEqual(data["total"], 1)

    def test_estimate_without_lines_totals_zero(self):
        self._estimate()
        row = self.get()["estimates_pending"]["results"][0]
        self.assertEqual((row["total"], row["line_count"]), ("0.00", 0))

    def test_approved_and_rejected_estimates_are_not_waiting(self):
        self._estimate(("1", "100000"), status_="APPROVED")
        self._estimate(("1", "100000"), status_="REJECTED")
        self.assertEqual(self.get()["estimates_pending"]["count"], 0)

    def test_estimates_newest_first(self):
        old = self._estimate(("1", "1"))
        new = self._estimate(("1", "2"))
        Estimate.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=3))
        ids = [r["id"] for r in self.get()["estimates_pending"]["results"]]
        self.assertEqual(ids, [str(new.id), str(old.id)])

    def test_list_is_capped_but_count_is_not(self):
        for _ in range(7):
            self._estimate(("1", "1000"))
        data = self.get()
        self.assertEqual(data["estimates_pending"]["count"], 7)
        self.assertEqual(len(data["estimates_pending"]["results"]), 5)
        self.assertEqual(data["total"], 7)

    def test_approving_through_the_existing_endpoint_clears_it(self):
        estimate = self._estimate(("1", "100000"))
        resp = self.client.post(f"/api/estimates/{estimate.id}/approve/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self.get()["estimates_pending"]["count"], 0)

    # --- work orders -----------------------------------------------------

    def test_only_qc_work_orders_are_ready_to_close(self):
        for s in ("OPEN", "IN_PROGRESS", "DONE", "CANCELLED"):
            self._work_order(s)
        qc = self._work_order("QC")
        data = self.get()
        self.assertEqual(data["work_orders_ready"]["count"], 1)
        self.assertEqual(data["work_orders_ready"]["results"][0]["id"], str(qc.id))
        self.assertEqual(data["total"], 1)

    def test_can_close_needs_a_responsible_mechanic(self):
        mechanic = Mechanic.objects.create(organization=self.org, name="Komang")
        with_mech = self._work_order("QC", mechanic=mechanic)
        without = self._work_order("QC")
        rows = {r["id"]: r for r in self.get()["work_orders_ready"]["results"]}
        self.assertTrue(rows[str(with_mech.id)]["can_close"])
        self.assertEqual(rows[str(with_mech.id)]["assigned_to_name"], "Komang")
        self.assertFalse(rows[str(without.id)]["can_close"])
        self.assertIsNone(rows[str(without.id)]["assigned_to_name"])

    def test_work_orders_oldest_waiting_first(self):
        first = self._work_order("QC")
        second = self._work_order("QC")
        WorkOrder.objects.filter(pk=second.pk).update(updated_at=timezone.now() - timedelta(hours=5))
        ids = [r["id"] for r in self.get()["work_orders_ready"]["results"]]
        self.assertEqual(ids, [str(second.id), str(first.id)])

    def test_closing_through_the_existing_endpoint_clears_it(self):
        mechanic = Mechanic.objects.create(organization=self.org, name="Komang")
        order = self._work_order("QC", mechanic=mechanic)
        resp = self.client.post(f"/api/work-orders/{order.id}/close/", {})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(self.get()["work_orders_ready"]["count"], 0)

    # --- restock ---------------------------------------------------------

    def test_restock_count_matches_the_restock_alerts_endpoint(self):
        Part.objects.create(organization=self.org, name="Alternator", stock_alert_level="MAHAL", current_stock=Decimal("0"))
        Part.objects.create(organization=self.org, name="Wiper", stock_alert_level="SEDANG", current_stock=Decimal("2"))
        Part.objects.create(organization=self.org, name="Coolant", stock_alert_level="CEPAT_HABIS", current_stock=Decimal("80"))
        alerts = self.client.get("/api/parts/restock-alerts/").data
        restock = self.get()["restock"]
        self.assertGreaterEqual(restock["count"], 1)   # the Alternator at 0, whatever the shop's numbers
        self.assertEqual(restock["count"], alerts["count"])
        self.assertEqual(restock["out_of_stock_count"], alerts["out_of_stock_count"])

    def test_restock_is_not_part_of_the_work_order_total(self):
        Part.objects.create(organization=self.org, name="Alternator", stock_alert_level="MAHAL", current_stock=Decimal("0"))
        data = self.get()
        self.assertGreaterEqual(data["restock"]["count"], 1)
        self.assertEqual(data["total"], 0)

    # --- tenancy / auth --------------------------------------------------

    def test_other_shops_never_show(self):
        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        customer = Customer.objects.create(organization=other, name="Orang Lain")
        vehicle = Vehicle.objects.create(
            organization=other, customer=customer, plate_number="DK 1 X",
            manufacture_year=2020, vehicle_type="Mobil", model="Brio", current_odometer_km=1000,
        )
        self._estimate(("1", "1"), vehicle=vehicle, org=other)
        self._work_order("QC", org=other, vehicle=vehicle)
        Part.objects.create(organization=other, name="Punya Orang", current_stock=Decimal("0"))
        before = self.client.get("/api/parts/restock-alerts/").data["count"]
        data = self.get()
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["restock"]["count"], before)

    def test_user_without_a_shop_gets_404(self):
        loner = CustomUser.objects.create_user(
            email="loner.actions@test.id", password="pass12345!", full_name="Loner",
        )
        self.client.force_authenticate(user=loner)
        self.assertEqual(self.client.get(URL).status_code, status.HTTP_404_NOT_FOUND)

    def test_anonymous_is_refused(self):
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(URL).status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
