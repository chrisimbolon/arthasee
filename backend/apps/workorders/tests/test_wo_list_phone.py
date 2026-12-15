# =============================================================================
# === backend/apps/workorders/tests/test_wo_list_phone.py ===
# =============================================================================
"""
15 Dec 2026 — Phase 3 ("WO di HP"): GET /api/work-orders/ gains
  - ?status=ACTIVE  — Antrean + Dikerjakan + QC together (phone: WO Aktif,
                      Foto ke WO)
  - photo_count     — per row, for the phone list
Everything else about the master list is unchanged (test_workorders.py).
"""
from datetime import date

from apps.authentication.models import CustomUser
from apps.invoicing.models import Invoice
from apps.organizations.models import Organization, OrganizationMembership
from apps.service.models import Customer, ServiceRecord, Vehicle
from rest_framework.test import APITestCase

from ..models import Mechanic, WorkOrder, WorkOrderPhoto

URL = "/api/work-orders/"


class WorkOrderListPhoneTests(APITestCase):
    # Same fixture as WorkOrderMasterListAPITests (test_workorders.py).
    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        self.customer = Customer.objects.create(organization=self.org, name="Brian Sira", phone="081234567890")
        self.mechanic = Mechanic.objects.create(organization=self.org, name="Budi")
        self.member = CustomUser.objects.create_user(
            email="member.wolistphone@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.member, role="member", is_active=True)
        self.client.force_authenticate(user=self.member)

    def _work_order(self, plate, *, status="OPEN"):
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number=plate,
            manufacture_year=2022, vehicle_type="Mobil", model="Honda Brio",
        )
        return WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=self.mechanic, status=status)

    def _invoiced_work_order(self, plate):
        wo = self._work_order(plate, status="DONE")
        record = ServiceRecord.objects.create(
            organization=self.org, vehicle=wo.vehicle, service_date=date.today(),
            odometer_km=15000, issue_description="Servis rutin",
        )
        wo.service_record = record
        wo.save(update_fields=["service_record"])
        return wo, Invoice.objects.create(service_record=record)

    def _photo(self, wo, stage="BEFORE"):
        return WorkOrderPhoto.objects.create(
            organization=self.org, work_order=wo, vehicle=wo.vehicle, stage=stage,
            image="private/wo-photos/x.webp", thumbnail="private/wo-photos/x_t.webp",
            source=WorkOrderPhoto.Source.OWNER,
        )

    def numbers(self, resp):
        return {row["number"] for row in resp.data["results"]}

    def test_active_means_open_in_progress_and_qc(self):
        keep = [self._work_order(f"BP 71{i:02d} AA", status=s) for i, s in enumerate(("OPEN", "IN_PROGRESS", "QC"))]
        self._work_order("BP 7190 AA", status="DONE")
        self._work_order("BP 7191 AA", status="CANCELLED")
        resp = self.client.get(URL, {"status": "ACTIVE"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.numbers(resp), {wo.number for wo in keep})
        self.assertEqual(resp.data["count"], 3)

    def test_active_combines_with_search(self):
        self._work_order("BP 7201 AA", status="OPEN")
        self._work_order("BP 7202 ZZ", status="QC")
        self._work_order("BP 7203 ZZ", status="DONE")
        resp = self.client.get(URL, {"status": "ACTIVE", "search": "ZZ"})
        self.assertEqual([r["vehicle_plate"] for r in resp.data["results"]], ["BP 7202 ZZ"])

    def test_single_status_filter_still_works(self):
        self._work_order("BP 7301 AA", status="OPEN")
        qc = self._work_order("BP 7302 AA", status="QC")
        resp = self.client.get(URL, {"status": "QC"})
        self.assertEqual(self.numbers(resp), {qc.number})

    def test_unknown_status_is_ignored_as_before(self):
        self._work_order("BP 7401 AA", status="OPEN")
        self._work_order("BP 7402 AA", status="DONE")
        self.assertEqual(self.client.get(URL, {"status": "BOGUS"}).data["count"], 2)

    def test_photo_count_per_row(self):
        two = self._work_order("BP 7501 AA", status="IN_PROGRESS")
        none = self._work_order("BP 7502 AA", status="OPEN")
        self._photo(two, "BEFORE")
        self._photo(two, "AFTER")
        rows = {r["id"]: r for r in self.client.get(URL).data["results"]}
        self.assertEqual(rows[str(two.id)]["photo_count"], 2)
        self.assertEqual(rows[str(none.id)]["photo_count"], 0)

    def test_photo_count_not_multiplied_by_the_invoice_join(self):
        wo, _invoice = self._invoiced_work_order("BP 7601 AA")
        self._photo(wo)
        self._photo(wo)
        self._photo(wo)
        row = next(r for r in self.client.get(URL).data["results"] if r["id"] == str(wo.id))
        self.assertEqual(row["photo_count"], 3)
        self.assertIsNotNone(row["payment_status"])

    def test_still_no_money_on_the_list(self):
        self._work_order("BP 7701 AA")
        row = self.client.get(URL).data["results"][0]
        self.assertNotIn("total", row)
        self.assertNotIn("total_is_final", row)
