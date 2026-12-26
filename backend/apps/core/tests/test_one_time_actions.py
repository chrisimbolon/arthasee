"""
26 Dec 2026 — Patch C: an action that can't be undone happens once.

Approve, close, cancel, receive, complete, correct: each used to check "already
done?" on the copy it was handed, so two devices (or a double tap) could both
pass. Now each one locks its row and reads the status again first (locks_row /
lock_row in apps.core.models).

Most tests load two copies BEFORE either acts — exactly what two requests
have in hand. TwoDevicesAtTheSameMomentTests uses two real database
connections to prove the second one really waits.
"""
import threading
from datetime import date
from decimal import Decimal
from unittest import mock

from apps.accounting.models import Account, JournalEntry
from apps.appointments.models import Appointment
from apps.estimates.models import Estimate, EstimateLineItem
from apps.estimates.tests.test_estimates import EstimateAPITestBase
from apps.estimates.views import EstimateDetailView, EstimateLineItemDetailView
from apps.inventory.models import StockOpnameSession
from apps.invoicing.models import Invoice
from apps.organizations.models import Organization
from apps.purchasing.models import GoodsReceivedNote, PurchaseOrder, Supplier
from apps.service.models import Customer, Vehicle
from apps.workorders.models import (Mechanic, WorkOrder, WorkOrderJobLine,
                                    WorkOrderMaterialLine)
from apps.workorders.views import (WorkOrderDetailView,
                                   WorkOrderMaterialLineDetailView,
                                   WorkOrderStatusUpdateView)
from django.core.management import call_command
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework import status


class OneTimeActionTestBase(EstimateAPITestBase):

    def setUp(self):
        super().setUp()
        self.part.refresh_from_db()  # the restock changed the stock in the database only

    def _two_copies(self, obj):
        return type(obj).objects.get(pk=obj.pk), type(obj).objects.get(pk=obj.pk)

    def _stock(self):
        self.part.refresh_from_db()
        return self.part.current_stock

    def _estimate(self):
        with transaction.atomic():
            estimate = Estimate.objects.create(organization=self.org, vehicle=self.vehicle)
        EstimateLineItem.objects.create(
            organization=self.org, estimate=estimate, kind="part", part=self.part,
            description="Kampas Rem", quantity=Decimal("2.00"), unit_price=Decimal("250000.00"),
        )
        return estimate

    def _wo(self, wo_status="QC", *, quantity="2.00"):
        mechanic = Mechanic.objects.create(organization=self.org, name="Alex")
        wo = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle, assigned_to=mechanic)
        WorkOrderMaterialLine.objects.create(
            organization=self.org, work_order=wo, part=self.part, quantity=Decimal(quantity),
        )
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="Ganti kampas rem", completed_at=timezone.now(),
        )
        wo.status = wo_status
        wo.save(update_fields=["status"])
        return wo


class EstimateOnceTests(OneTimeActionTestBase):

    def test_approving_twice_makes_one_work_order_and_takes_stock_once(self):
        first, second = self._two_copies(self._estimate())
        first.approve(approved_by=self.owner)
        with self.assertRaises(ValueError):
            second.approve(approved_by=self.owner)
        self.assertEqual(WorkOrder.objects.count(), 1)
        self.assertEqual(self._stock(), Decimal("8.00"))

    def test_an_approved_estimate_cannot_be_rejected_from_a_stale_copy(self):
        first, second = self._two_copies(self._estimate())
        first.approve(approved_by=self.owner)
        with self.assertRaises(ValueError):
            second.reject(reason="TOO_EXPENSIVE")
        self.assertEqual(Estimate.objects.get(pk=first.pk).status, "APPROVED")

    def test_saving_a_note_from_a_stale_page_does_not_undo_the_approval(self):
        first, stale = self._two_copies(self._estimate())
        first.approve(approved_by=self.owner)
        with mock.patch.object(EstimateDetailView, "get_object", return_value=stale):
            resp = self.client.put(f"/api/estimates/{stale.pk}/", {"diagnosis_notes": "Asap tebal"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        fresh = Estimate.objects.get(pk=first.pk)
        self.assertEqual(fresh.status, "APPROVED")
        self.assertIsNotNone(fresh.work_order_id)

    def test_a_line_cannot_be_deleted_once_approved(self):
        estimate = self._estimate()
        stale_line = EstimateLineItem.objects.select_related("estimate").get(estimate=estimate)
        Estimate.objects.get(pk=estimate.pk).approve(approved_by=self.owner)
        with mock.patch.object(EstimateLineItemDetailView, "get_object", return_value=stale_line):
            resp = self.client.delete(f"/api/estimates/line-items/{stale_line.pk}/")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(EstimateLineItem.objects.filter(pk=stale_line.pk).exists())


class WorkOrderOnceTests(OneTimeActionTestBase):

    def test_closing_twice_makes_one_service_record(self):
        first, second = self._two_copies(self._wo())
        record = first.close(closed_by=self.owner)
        with self.assertRaises(ValueError):
            second.close(closed_by=self.owner)
        self.assertEqual(WorkOrder.objects.get(pk=first.pk).service_record_id, record.pk)
        self.assertEqual(self.vehicle.service_records.count(), 1)

    def test_cancelling_twice_returns_the_stock_once(self):
        first, second = self._two_copies(self._wo())
        first.cancel()
        with self.assertRaises(ValueError):
            second.cancel()
        self.assertEqual(self._stock(), Decimal("10.00"))

    def test_a_closed_wo_cannot_be_cancelled_from_a_stale_copy(self):
        first, second = self._two_copies(self._wo())
        first.close(closed_by=self.owner)
        with self.assertRaises(ValueError):
            second.cancel()
        self.assertEqual(self._stock(), Decimal("8.00"))

    def test_saving_a_note_from_a_stale_page_does_not_reopen_the_wo(self):
        first, stale = self._two_copies(self._wo())
        first.close(closed_by=self.owner)
        with mock.patch.object(WorkOrderDetailView, "get_object", return_value=stale):
            resp = self.client.put(f"/api/work-orders/{stale.pk}/", {"notes": "Cek lagi"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        fresh = WorkOrder.objects.get(pk=first.pk)
        self.assertEqual(fresh.status, "DONE")
        self.assertIsNotNone(fresh.service_record_id)

    def test_a_late_status_tap_does_not_reopen_the_wo(self):
        first, stale = self._two_copies(self._wo())
        first.close(closed_by=self.owner)
        with mock.patch.object(WorkOrderStatusUpdateView, "get_object", return_value=stale):
            resp = self.client.patch(
                f"/api/work-orders/{stale.pk}/status/", {"status": "IN_PROGRESS"}, format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(WorkOrder.objects.get(pk=first.pk).status, "DONE")

    def test_a_part_cannot_join_a_closed_wo(self):
        """Its cost would enter WIP after everything had left it."""
        wo, stale = self._two_copies(self._wo())
        wo.close(closed_by=self.owner)
        with self.assertRaisesMessage(ValueError, "sudah selesai"):
            WorkOrderMaterialLine.objects.create(
                organization=self.org, work_order=stale, part=self.part, quantity=Decimal("1.00"),
            )
        self.assertEqual(self._stock(), Decimal("8.00"))

    def test_deleting_the_same_part_line_twice_returns_the_stock_once(self):
        wo = self._wo("IN_PROGRESS")
        line = WorkOrderMaterialLine.objects.get(work_order=wo)
        stale = WorkOrderMaterialLine.objects.get(pk=line.pk)
        url = f"/api/work-orders/material-lines/{line.pk}/"
        self.assertEqual(self.client.delete(url).status_code, status.HTTP_200_OK)
        with mock.patch.object(WorkOrderMaterialLineDetailView, "get_object", return_value=stale):
            resp = self.client.delete(url)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(self._stock(), Decimal("10.00"))


class OtherOneTimeActionTests(OneTimeActionTestBase):

    def _po(self):
        supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")
        return PurchaseOrder.create_order(
            organization=self.org, supplier=supplier, order_date=date.today(),
            lines=[{"part": self.part, "quantity_ordered": Decimal("5.00"), "unit_cost": Decimal("100000.00")}],
        )

    def _receive(self, po, quantity="5.00"):
        return GoodsReceivedNote.receive(
            organization=self.org, purchase_order=po,
            lines=[{
                "purchase_order_line_item": po.line_items.first(),
                "quantity": Decimal(quantity), "unit_cost": Decimal("100000.00"),
            }],
        )

    def test_receiving_the_same_delivery_twice_is_refused(self):
        first, second = self._two_copies(self._po())
        self._receive(first)
        with self.assertRaises(ValueError):
            self._receive(second)
        self.assertEqual(self._stock(), Decimal("15.00"))

    def test_a_received_po_cannot_be_cancelled_from_a_stale_copy(self):
        first, second = self._two_copies(self._po())
        self._receive(first)
        with self.assertRaises(ValueError):
            second.cancel()

    def test_receiving_uses_the_amended_quantity(self):
        po = self._po()
        stale_line = po.line_items.first()
        po.line_items.first().amend_quantity(Decimal("3.00"))
        with self.assertRaises(ValueError):
            GoodsReceivedNote.receive(
                organization=self.org, purchase_order=po,
                lines=[{
                    "purchase_order_line_item": stale_line,
                    "quantity": Decimal("5.00"), "unit_cost": Decimal("100000.00"),
                }],
            )

    def test_completing_a_stock_opname_twice_corrects_the_stock_once(self):
        session = StockOpnameSession.start_session(organization=self.org, part_ids=[str(self.part.pk)])
        session.line_items.get().record_count(Decimal("7.00"))
        first, second = self._two_copies(session)
        first.complete()
        with self.assertRaises(ValueError):
            second.complete()
        self.assertEqual(self._stock(), Decimal("7.00"))

    def test_a_count_cannot_change_after_the_opname_is_complete(self):
        session = StockOpnameSession.start_session(organization=self.org, part_ids=[str(self.part.pk)])
        session.line_items.get().record_count(Decimal("7.00"))
        stale_line = StockOpnameSession.objects.get(pk=session.pk).line_items.select_related("session").get()
        StockOpnameSession.objects.get(pk=session.pk).complete()
        with self.assertRaises(ValueError):
            stale_line.record_count(Decimal("9.00"))

    def test_converting_a_booking_twice_makes_one_work_order(self):
        booking = Appointment.create_if_available(
            customer=self.customer, vehicle=self.vehicle, requested_date=date.today(),
        )
        first, second = self._two_copies(booking)
        first.convert_to_work_order()
        with self.assertRaises(ValueError):
            second.convert_to_work_order()
        self.assertEqual(WorkOrder.objects.count(), 1)


class InvoiceCannotBeReissuedTests(OneTimeActionTestBase):

    def _invoice(self):
        record = self._wo().close(closed_by=self.owner)
        resp = self.client.post(
            f"/api/service-records/{record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa", "quantity": 1, "unit_price": "300000"}]}, format="json",
        )
        return Invoice.objects.get(pk=resp.data["invoice"]["id"])

    def _set(self, invoice, value):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.patch(f"/api/invoices/{invoice.id}/status/", {"status": value}, format="json")

    def test_a_cancelled_invoice_stays_cancelled(self):
        invoice = self._invoice()
        for value in ("ISSUED", "CANCELLED"):
            self.assertEqual(self._set(invoice, value).status_code, status.HTTP_200_OK)
        resp = self._set(invoice, "ISSUED")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("Dibatalkan", resp.data["message"])
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "CANCELLED")
        ar = Account.objects.get(organization=self.org, code="1201")
        self.assertEqual(ar.balance(), Decimal("0"))

    def test_a_cancelled_draft_stays_cancelled(self):
        invoice = self._invoice()
        self._set(invoice, "CANCELLED")
        self.assertEqual(self._set(invoice, "ISSUED").status_code, status.HTTP_409_CONFLICT)
        self.assertFalse(JournalEntry.objects.filter(event_type="InvoiceIssued").exists())

    def test_a_paid_invoice_cannot_be_set_back_to_issued(self):
        invoice = self._invoice()
        Invoice.objects.filter(pk=invoice.pk).update(status="PAID")
        self.assertEqual(self._set(invoice, "ISSUED").status_code, status.HTTP_409_CONFLICT)


class TwoDevicesAtTheSameMomentTests(TransactionTestCase):
    """The real thing: two connections, the second one starts mid-approval."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        customer = Customer.objects.create(organization=self.org, name="Brian Sira")
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=customer, plate_number="BP 5501 AA",
            manufacture_year=2021, vehicle_type="Mobil", model="Toyota Avanza",
        )
        with transaction.atomic():
            self.estimate = Estimate.objects.create(organization=self.org, vehicle=vehicle)

    def test_the_second_device_waits_and_is_then_refused(self):
        first = Estimate.objects.get(pk=self.estimate.pk)
        second = Estimate.objects.get(pk=self.estimate.pk)  # still PENDING in memory
        result = {}

        def second_device():
            try:
                second.approve()
                result["outcome"] = "approved"
            except Exception as exc:  # reported by the assertion below
                result["outcome"] = type(exc).__name__
            finally:
                connection.close()

        thread = threading.Thread(target=second_device, daemon=True)
        with transaction.atomic():
            first.approve()
            thread.start()
            thread.join(timeout=1)
            self.assertTrue(thread.is_alive(), "the second device did not wait for the first")
        thread.join(timeout=20)
        self.assertEqual(result.get("outcome"), "ValueError")
        self.assertEqual(WorkOrder.objects.count(), 1)
