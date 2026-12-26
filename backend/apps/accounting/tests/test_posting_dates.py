"""
26 Dec 2026 — Patch B: a journal posts on the date the person chose.

The app used to CHECK the chosen date against the closed months and then post
the journal today. Supplier invoices, purchase returns and Work Order closing
now freeze that date on their event (Roadmap Principle #12), and Piutang counts
an invoice from the day it was issued, so the reports and the ledger agree at
every month end.
"""
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

from apps.accounting import journal_generator, reports
from apps.accounting.models import Account, AccountingPeriod, JournalEntry
from apps.accounting.periods import safe_local_date
from apps.core.models import Outbox
from apps.invoicing.models import Invoice
from apps.invoicing.tests.test_invoicing import InvoicingAPITestBase
from apps.organizations.models import Organization
from apps.payments.models import OperatingExpense
from apps.purchasing.models import (GoodsReceivedNote, PurchaseOrder,
                                    PurchaseReturn, Supplier, SupplierInvoice)
from apps.workorders.events import WorkOrderCompleted
from apps.workorders.models import (WorkOrder, WorkOrderJobLine,
                                    WorkOrderMaterialLine)
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework import status

from .period_helpers import seed_periods_covering

NEW_YEARS_EVE = date(2025, 12, 31)


def _today():
    return safe_local_date(timezone.now())


def _noon(day):
    return timezone.make_aware(datetime(day.year, day.month, day.day, 12, 0))


class SupplierDocumentDateTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        seed_periods_covering(self.org, date(2025, 12, 1))
        self.supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")

    def _record(self, invoice_date):
        with self.captureOnCommitCallbacks(execute=True):
            return SupplierInvoice.record(
                organization=self.org, supplier=self.supplier,
                amount=Decimal("450000.00"), invoice_date=invoice_date,
            )

    def test_supplier_invoice_posts_on_its_own_date(self):
        self._record(NEW_YEARS_EVE)
        entry = JournalEntry.objects.get(event_type="SupplierInvoiceReceived")
        self.assertEqual(entry.posting_date, NEW_YEARS_EVE)
        self.assertEqual((entry.accounting_period.year, entry.accounting_period.month), (2025, 12))

    def test_utang_report_and_ledger_agree_on_both_sides_of_new_year(self):
        """The bug itself: 31 Dec in the Utang report, today in the ledger."""
        self._record(NEW_YEARS_EVE)
        for as_of, owed in ((date(2025, 12, 30), "0"), (NEW_YEARS_EVE, "450000"), (date(2026, 1, 1), "450000")):
            result = reports.reconcile_control_account(self.org, "2001", as_of=as_of)
            self.assertTrue(result["is_reconciled"], (as_of, result))
            self.assertEqual(result["gl_balance"], Decimal(owed), as_of)

    def test_supplier_invoice_date_may_arrive_as_text(self):
        self._record("2025-12-31")
        self.assertEqual(
            JournalEntry.objects.get(event_type="SupplierInvoiceReceived").posting_date, NEW_YEARS_EVE,
        )

    def test_future_supplier_invoice_is_refused_and_writes_nothing(self):
        with self.assertRaisesMessage(ValueError, "Tanggal Invoice"):
            self._record(_today() + timedelta(days=1))
        self.assertFalse(SupplierInvoice.objects.exists())
        self.assertFalse(Outbox.objects.exists())

    def _received_grn(self):
        from apps.inventory.models import Part
        part = Part.objects.create(
            organization=self.org, name="Oli Mesin", unit="liter", unit_price=Decimal("75000.00"),
        )
        po = PurchaseOrder.create_order(
            organization=self.org, supplier=self.supplier, order_date=date(2025, 12, 20),
            lines=[{"part": part, "quantity_ordered": Decimal("10.00"), "unit_cost": Decimal("45000.00")}],
        )
        with self.captureOnCommitCallbacks(execute=True):
            return GoodsReceivedNote.receive(
                organization=self.org, purchase_order=po, received_at=_noon(date(2025, 12, 29)),
                lines=[{
                    "purchase_order_line_item": po.line_items.first(),
                    "quantity": Decimal("10.00"), "unit_cost": Decimal("45000.00"),
                }],
            )

    def _return(self, grn, return_date):
        with self.captureOnCommitCallbacks(execute=True):
            return PurchaseReturn.create_return(
                organization=self.org, goods_received_note=grn, return_date=return_date, reason="Rusak",
                lines=[{"grn_line_item": grn.line_items.first(), "quantity": Decimal("2.00")}],
            )

    def test_purchase_return_posts_on_the_return_date(self):
        self._return(self._received_grn(), _noon(NEW_YEARS_EVE))
        self.assertEqual(
            JournalEntry.objects.get(event_type="PurchaseReturned").posting_date, NEW_YEARS_EVE,
        )

    def test_future_purchase_return_is_refused(self):
        grn = self._received_grn()
        with self.assertRaisesMessage(ValueError, "Tanggal Retur"):
            self._return(grn, timezone.now() + timedelta(days=1))
        self.assertFalse(PurchaseReturn.objects.exists())

    def test_operating_expense_uses_the_shops_day_not_the_utc_one(self):
        """18:30 UTC on 31 Dec is 01:30 on 1 Jan in the shop."""
        paid_at = datetime.fromisoformat("2025-12-31T18:30:00+00:00")
        with self.captureOnCommitCallbacks(execute=True):
            OperatingExpense.record(
                organization=self.org, account=Account.objects.get(organization=self.org, code="6003"),
                amount=Decimal("100000.00"), paid_at=paid_at,
            )
        self.assertEqual(
            JournalEntry.objects.get(event_type="OperatingExpenseRecorded").posting_date, date(2026, 1, 1),
        )


class WorkOrderPostingDateTests(InvoicingAPITestBase):

    def setUp(self):
        super().setUp()
        self.today = _today()
        # 40 days back is always at least one whole month earlier.
        self.earlier = self.today - timedelta(days=40)
        seed_periods_covering(self.org, self.today - timedelta(days=70))

    def _ready_wo(self, *, with_part=True):
        wo = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle, assigned_to=self.mechanic)
        if with_part:
            with self.captureOnCommitCallbacks(execute=True):
                WorkOrderMaterialLine.objects.create(
                    organization=self.org, work_order=wo, part=self.part, quantity=Decimal("2.00"),
                )
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="Ganti kampas rem", completed_at=timezone.now(),
        )
        wo.status = "QC"
        wo.save(update_fields=["status"])
        return wo

    def _part_added_on(self, wo, day):
        WorkOrderMaterialLine.objects.filter(work_order=wo).update(created_at=_noon(day))

    def _close(self, wo, service_date):
        with self.captureOnCommitCallbacks(execute=True):
            return wo.close(service_date=service_date, closed_by=self.owner)

    def _hpp_date(self, wo):
        row = Outbox.objects.get(event_type="WorkOrderCompleted", payload__work_order_id=str(wo.id))
        self.assertEqual(row.status, Outbox.Status.PROCESSED)
        return JournalEntry.objects.get(reference_event_id=row.event_id).posting_date

    def test_hpp_posts_on_tanggal_servis(self):
        wo = self._ready_wo()
        self._part_added_on(wo, self.earlier - timedelta(days=5))
        record = self._close(wo, self.earlier)
        self.assertEqual(self._hpp_date(wo), self.earlier)
        self.assertEqual(record.service_date, self.earlier)

    def test_hpp_never_posts_before_the_last_part_was_added(self):
        """The part went into WIP today; it can't leave it 40 days ago."""
        wo = self._ready_wo()
        record = self._close(wo, self.earlier)
        self.assertEqual(self._hpp_date(wo), self.today)
        self.assertEqual(record.service_date, self.earlier)  # the service history keeps the real day
        wip = Account.objects.get(organization=self.org, code="1302")
        self.assertEqual(wip.balance(as_of=self.earlier), Decimal("0"))
        self.assertEqual(wip.balance(), Decimal("0"))

    def _close_month_of(self, day):
        AccountingPeriod.objects.filter(
            organization=self.org, start_date__lte=day, end_date__gte=day,
        ).update(is_closed=True)

    def test_closed_month_is_checked_against_the_posting_date(self):
        """Service in a closed month, part added today: posts today, allowed."""
        self._close_month_of(self.earlier)
        wo = self._ready_wo()
        self._close(wo, self.earlier)
        self.assertEqual(self._hpp_date(wo), self.today)

    def test_posting_into_a_closed_month_is_refused(self):
        wo = self._ready_wo()
        self._part_added_on(wo, self.earlier)
        self._close_month_of(self.earlier)
        with self.assertRaisesMessage(ValueError, "ditutup"):
            self._close(wo, self.earlier)
        wo.refresh_from_db()
        self.assertEqual(wo.status, "QC")

    def test_future_tanggal_servis_is_refused_over_http(self):
        wo = self._ready_wo(with_part=False)
        tomorrow = self.today + timedelta(days=1)
        resp = self.client.post(
            f"/api/work-orders/{wo.id}/close/", {"service_date": tomorrow.isoformat()}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("Tanggal Servis", resp.data["message"])
        wo.refresh_from_db()
        self.assertEqual(wo.status, "QC")

    def test_an_event_stored_before_this_patch_still_replays(self):
        """Old Outbox rows have no transaction_date: posted on occurred_at."""
        from apps.core.events.registry import reconstruct_event

        row = Outbox.objects.create(
            organization=self.org, event_id=uuid.uuid4(), event_type="WorkOrderCompleted",
            occurred_at=_noon(self.earlier), status=Outbox.Status.FAILED,
            payload={
                "work_order_id": str(uuid.uuid4()), "service_record_id": str(uuid.uuid4()),
                "amount": "5000.00", "material_line_count": 1,
            },
        )
        event = reconstruct_event(row)
        self.assertIsInstance(event, WorkOrderCompleted)
        self.assertIsNone(event.transaction_date)
        self.assertEqual(journal_generator.post_for_event(event).posting_date, self.earlier)


class ReceivableDateTests(InvoicingAPITestBase):

    def setUp(self):
        super().setUp()
        self.today = _today()
        self.earlier = self.today - timedelta(days=40)
        seed_periods_covering(self.org, self.today - timedelta(days=70))

    def _draft(self):
        resp = self.client.post(
            f"/api/service-records/{self.service_record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa", "quantity": 1, "unit_price": "300000"}]}, format="json",
        )
        return Invoice.objects.get(pk=resp.data["invoice"]["id"])

    def _set_status(self, invoice, value):
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.patch(f"/api/invoices/{invoice.id}/status/", {"status": value}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()

    def _issued_earlier(self):
        """Issued 40 days ago, in the event and in the ledger."""
        invoice = self._draft()
        self._set_status(invoice, "ISSUED")
        Outbox.objects.filter(event_id=invoice.issued_event_id).update(occurred_at=_noon(self.earlier))
        JournalEntry.objects.filter(reference_event_id=invoice.issued_event_id).update(posting_date=self.earlier)
        return invoice

    def _assert_piutang(self, as_of, expected):
        result = reports.reconcile_control_account(self.org, "1201", as_of=as_of)
        self.assertEqual(result["subledger_total"], Decimal(expected), as_of)
        self.assertTrue(result["is_reconciled"], (as_of, result))

    def test_invoice_counts_from_the_day_it_was_issued_not_drafted(self):
        invoice = self._draft()
        Invoice.objects.filter(pk=invoice.pk).update(created_at=_noon(self.earlier))
        self._set_status(invoice, "ISSUED")
        self._assert_piutang(self.today - timedelta(days=1), "0")
        self._assert_piutang(self.today, "300000")

    def test_cancelled_invoice_was_still_owed_until_it_was_cancelled(self):
        invoice = self._issued_earlier()
        self._set_status(invoice, "CANCELLED")
        self._assert_piutang(self.earlier - timedelta(days=1), "0")
        self._assert_piutang(self.earlier, "300000")
        self._assert_piutang(self.today - timedelta(days=1), "300000")
        self._assert_piutang(self.today, "0")

    def test_age_is_counted_from_the_issue_date(self):
        self._issued_earlier()
        row = reports.aging_ar(self.org, as_of=self.today)["invoices"][0]
        self.assertEqual(row["age_days"], 40)
        self.assertEqual(row["bucket"], "31-60")

    def test_without_its_event_an_invoice_falls_back_to_created_at(self):
        invoice = self._issued_earlier()
        Outbox.objects.filter(event_id=invoice.issued_event_id).delete()
        Invoice.objects.filter(pk=invoice.pk).update(created_at=_noon(self.earlier))
        self._assert_piutang(self.earlier, "300000")
