"""
27 Dec 2026 — no new job for a vehicle whose last job is not billed or not
paid (unpaid_jobs.py): the same rule at every door, what the owner may allow,
and what is left alone.
"""
from datetime import timedelta
from decimal import Decimal

from apps.appointments.models import Appointment
from apps.authentication.models import CustomUser
from apps.contracts.models import Contract, ContractVehicle
from apps.estimates.models import Estimate
from apps.estimates.tests.test_estimates import EstimateAPITestBase
from apps.invoicing.models import Invoice
from apps.organizations.models import OrganizationMembership
from apps.payments.models import Payment
from apps.service.models import Vehicle
from django.utils import timezone
from rest_framework import status

from ..models import Mechanic, UnpaidJobOverride, WorkOrder, WorkOrderJobLine
from .billing_helpers import bill, settle


class UnpaidJobsTestBase(EstimateAPITestBase):

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        self.mechanic = Mechanic.objects.create(organization=self.org, name="Tommy")

    def _finished(self, vehicle=None):
        """A Work Order that went through QC and was closed; no invoice yet."""
        wo = WorkOrder.objects.create(
            organization=self.org, vehicle=vehicle or self.vehicle, assigned_to=self.mechanic,
        )
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="Ganti shock", completed_at=timezone.now(),
        )
        wo.status = "QC"
        wo.save(update_fields=["status"])
        record = wo.close(closed_by=self.owner)
        wo.refresh_from_db()
        return wo, record

    def _estimate(self, reason=None, vehicle=None):
        body = {} if reason is None else {"unpaid_reason": reason}
        return self.client.post(f"/api/vehicles/{(vehicle or self.vehicle).id}/estimates/", body, format="json")

    def _as_staff(self):
        staff = CustomUser.objects.create_user(email="sa.unpaid@test.id", password="pass12345!", full_name="Staf")
        OrganizationMembership.objects.create(organization=self.org, user=staff, role="member", is_active=True)
        self.client.force_authenticate(user=staff)

    def assertBlocked(self, resp, *kinds):
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT, resp.data)
        self.assertEqual(resp.data["code"], "UNPAID_JOBS")
        self.assertEqual([item["kind"] for item in resp.data["unpaid"]["items"]], list(kinds))


class WhatBlocksTests(UnpaidJobsTestBase):

    def test_a_finished_job_without_an_invoice_blocks(self):
        wo, record = self._finished()
        resp = self._estimate()
        self.assertBlocked(resp, "UNBILLED")
        self.assertIn(f"WO #{wo.number} belum dibuatkan invoice", resp.data["message"])
        self.assertEqual(resp.data["unpaid"]["items"][0]["service_record_id"], str(record.id))
        self.assertFalse(Estimate.objects.exists())

    def test_a_draft_invoice_blocks(self):
        bill(self._finished()[1], status="DRAFT")
        self.assertBlocked(self._estimate(), "DRAFT")

    def test_an_unpaid_invoice_blocks_and_says_how_much(self):
        bill(self._finished()[1])
        resp = self._estimate()
        self.assertBlocked(resp, "UNPAID")
        self.assertIn("Rp 300.000", resp.data["message"])

    def test_a_partly_paid_invoice_blocks_for_the_rest(self):
        invoice = bill(self._finished()[1])
        Payment.record(invoice=invoice, amount=Decimal("100000"), method="cash")
        resp = self._estimate()
        self.assertBlocked(resp, "UNPAID")
        self.assertEqual(resp.data["unpaid"]["items"][0]["amount"], "200000.00")

    def test_past_the_due_date_blocks_but_on_the_due_date_it_does_not(self):
        invoice = bill(self._finished()[1], due_date=self.today)
        report = self.client.get(f"/api/vehicles/{self.vehicle.id}/unpaid-jobs/").data
        self.assertFalse(report["blocked"])
        self.assertEqual([item["kind"] for item in report["items"]], ["NOT_DUE"])
        Invoice.objects.filter(pk=invoice.pk).update(due_date=self.today - timedelta(days=1))
        self.assertBlocked(self._estimate(), "UNPAID")

    def test_agreed_credit_is_allowed(self):
        bill(self._finished()[1], due_date=self.today + timedelta(days=14))
        self.assertEqual(self._estimate().status_code, status.HTTP_201_CREATED)

    def test_paid_cancelled_and_free_jobs_do_not_block(self):
        settle(self._finished()[1])
        bill(self._finished()[1], status="CANCELLED")
        bill(self._finished()[1], amount="0")  # a warranty job, issued at Rp 0
        self.assertEqual(self._estimate().status_code, status.HTTP_201_CREATED)

    def test_a_cancelled_work_order_owes_nothing(self):
        WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle).cancel()
        self.assertEqual(self._estimate().status_code, status.HTTP_201_CREATED)


class ExemptionTests(UnpaidJobsTestBase):

    def _contract(self, status_="ACTIVE"):
        contract = Contract.objects.create(
            organization=self.org, customer=self.customer, title="Pemeliharaan Kendaraan",
            fiscal_year=self.today.year, termin_count=4, status=status_,
        )
        ContractVehicle.objects.create(
            organization=self.org, contract=contract, vehicle=self.vehicle, allocated_budget=Decimal("21600000"),
        )

    def test_a_vehicle_under_an_active_contract_is_exempt(self):
        self._finished()
        self._contract()
        self.assertEqual(self._estimate().status_code, status.HTTP_201_CREATED)

    def test_an_ended_contract_is_not_an_exemption(self):
        self._finished()
        self._contract("EXPIRED")
        self.assertBlocked(self._estimate(), "UNBILLED")

    def test_the_customers_other_car_is_shown_but_does_not_block(self):
        other = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number="BP 7777 ZZ",
            manufacture_year=2020, vehicle_type="Mobil", model="Toyota Rush",
        )
        bill(self._finished(other)[1])
        report = self.client.get(f"/api/vehicles/{self.vehicle.id}/unpaid-jobs/").data
        self.assertFalse(report["blocked"])
        self.assertEqual([item["vehicle_plate"] for item in report["other_vehicles"]], ["BP 7777 ZZ"])
        self.assertEqual(self._estimate().status_code, status.HTTP_201_CREATED)


class OwnerMayAllowTests(UnpaidJobsTestBase):

    def test_the_owner_allows_it_with_a_reason_and_it_is_recorded(self):
        invoice = bill(self._finished()[1])
        self.assertTrue(self._estimate().data["unpaid"]["can_override"])
        resp = self._estimate(reason="  Langganan lama, bayar tanggal 5  ")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        saved = UnpaidJobOverride.objects.get()
        self.assertEqual(
            (saved.allowed_by, saved.reason, saved.amount, saved.invoice_ids, str(saved.estimate_id)),
            (self.owner, "Langganan lama, bayar tanggal 5", Decimal("300000.00"), [str(invoice.id)],
             resp.data["estimate"]["id"]),
        )
        report = self.client.get(f"/api/vehicles/{self.vehicle.id}/unpaid-jobs/").data
        self.assertEqual(report["past_overrides"][0]["reason"], "Langganan lama, bayar tanggal 5")

    def test_a_blank_reason_is_not_a_reason(self):
        bill(self._finished()[1])
        self.assertBlocked(self._estimate(reason="   "), "UNPAID")
        self.assertFalse(UnpaidJobOverride.objects.exists())

    def test_staff_cannot_allow_it(self):
        bill(self._finished()[1])
        self._as_staff()
        resp = self._estimate(reason="Boleh kata saya")
        self.assertBlocked(resp, "UNPAID")
        self.assertFalse(resp.data["unpaid"]["can_override"])
        self.assertFalse(UnpaidJobOverride.objects.exists())

    def test_not_even_the_owner_can_skip_making_the_invoice(self):
        bill(self._finished()[1])
        self._finished()
        resp = self._estimate(reason="Nanti saja")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(resp.data["unpaid"]["must_bill"])
        self.assertFalse(resp.data["unpaid"]["can_override"])

    def test_the_next_estimate_asks_again(self):
        bill(self._finished()[1])
        first = self._estimate(reason="Sekali ini")
        Estimate.objects.get(pk=first.data["estimate"]["id"]).reject()
        self.assertBlocked(self._estimate(), "UNPAID")


class EveryDoorTests(UnpaidJobsTestBase):

    def _approve(self, estimate_id, reason=None):
        body = {} if reason is None else {"unpaid_reason": reason}
        return self.client.post(f"/api/estimates/{estimate_id}/approve/", body, format="json")

    def test_approving_does_not_ask_twice_for_what_the_owner_allowed(self):
        bill(self._finished()[1])
        estimate_id = self._estimate(reason="Bayar minggu depan").data["estimate"]["id"]
        self._as_staff()
        self.assertEqual(self._approve(estimate_id).status_code, status.HTTP_200_OK)
        self.assertEqual(UnpaidJobOverride.objects.count(), 1)

    def test_an_estimate_older_than_the_debt_is_stopped_at_approval(self):
        estimate = Estimate.objects.create(organization=self.org, vehicle=self.vehicle)
        bill(self._finished()[1])
        self.assertBlocked(self._approve(estimate.id), "UNPAID")
        estimate.refresh_from_db()
        self.assertEqual(estimate.status, "PENDING")
        self.assertEqual(self._approve(estimate.id, "Mobil dipakai kerja").status_code, status.HTTP_200_OK)
        self.assertEqual(UnpaidJobOverride.objects.get().estimate, estimate)

    def test_a_debt_that_appeared_later_asks_again(self):
        bill(self._finished()[1])
        estimate_id = self._estimate(reason="Yang pertama saja").data["estimate"]["id"]
        bill(self._finished()[1], amount="900000")
        self.assertBlocked(self._approve(estimate_id), "UNPAID", "UNPAID")

    def test_a_direct_work_order(self):
        bill(self._finished()[1])
        url = f"/api/vehicles/{self.vehicle.id}/work-orders/"
        self.assertBlocked(self.client.post(url, {}, format="json"), "UNPAID")
        resp = self.client.post(url, {"unpaid_reason": "Mogok di jalan"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(str(UnpaidJobOverride.objects.get().work_order_id), resp.data["work_order"]["id"])

    def test_a_booking_that_becomes_a_work_order(self):
        bill(self._finished()[1])
        booking = Appointment.create_if_available(
            customer=self.customer, vehicle=self.vehicle, requested_date=self.today,
        )
        url = f"/api/appointments/{booking.id}/convert/"
        self.assertBlocked(self.client.post(url, {}, format="json"), "UNPAID")
        booking.refresh_from_db()
        self.assertEqual(booking.status, "CONFIRMED")
        resp = self.client.post(url, {"unpaid_reason": "Sudah janji"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(str(UnpaidJobOverride.objects.get().work_order_id), resp.data["work_order_id"])


class NotBilledOnRingkasanTests(UnpaidJobsTestBase):

    def _card(self):
        data = self.client.get("/api/dashboard/action-items/").data
        return data["jobs_unbilled"], data["total"]

    def test_finished_jobs_stay_listed_until_the_invoice_is_issued(self):
        wo, record = self._finished()
        card, total = self._card()
        self.assertEqual((card["count"], total), (1, 1))
        self.assertEqual(card["results"][0]["number"], wo.number)
        self.assertIsNone(card["results"][0]["invoice_id"])

        invoice = bill(record, status="DRAFT")
        self.assertEqual(self._card()[0]["results"][0]["invoice_id"], str(invoice.id))

        Invoice.objects.filter(pk=invoice.pk).update(status="ISSUED")
        self.assertEqual(self._card()[0]["count"], 0)
