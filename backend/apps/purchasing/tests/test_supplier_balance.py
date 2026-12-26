"""
26 Dec 2026 — Patch C: goods returned on an unpaid supplier invoice.

The return already lowered Utang (2001) in the ledger, but the app still paid
the full amount (2001 went negative) and the Utang report still showed it.
Chris's decision: pay only the remainder. SupplierInvoice.balance_due() is now
the one number for the payment, the report, Ringkasan and the screens.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from apps.accounting import reports
from apps.accounting.models import Account
from apps.accounting.periods import safe_local_date
from apps.accounting.tests.period_helpers import seed_periods_covering
from apps.payments.models import SupplierPayment
from django.utils import timezone
from rest_framework import status

from ..models import (GoodsReceivedNote, PurchaseOrder, PurchaseReturn,
                      SupplierInvoice)
from .test_purchasing import PurchasingAPITestBase


class SupplierBalanceTests(PurchasingAPITestBase):

    def setUp(self):
        super().setUp()
        self.today = safe_local_date(timezone.now())
        seed_periods_covering(self.org, self.today - timedelta(days=40))
        self.grn = self._receive()

    def _at(self, days_ago):
        day = self.today - timedelta(days=days_ago)
        return timezone.make_aware(datetime(day.year, day.month, day.day, 12, 0))

    def _receive(self):
        po = PurchaseOrder.create_order(
            organization=self.org, supplier=self.supplier, order_date=self.today - timedelta(days=30),
            lines=[{"part": self.part, "quantity_ordered": Decimal("10.00"), "unit_cost": Decimal("45000.00")}],
        )
        with self.captureOnCommitCallbacks(execute=True):
            return GoodsReceivedNote.receive(
                organization=self.org, purchase_order=po, received_at=self._at(25),
                lines=[{
                    "purchase_order_line_item": po.line_items.first(),
                    "quantity": Decimal("10.00"), "unit_cost": Decimal("45000.00"),
                }],
            )

    def _invoice(self, amount="450000.00"):
        with self.captureOnCommitCallbacks(execute=True):
            return SupplierInvoice.record(
                organization=self.org, supplier=self.supplier, amount=Decimal(amount),
                invoice_date=self.today - timedelta(days=20), goods_received_notes=[self.grn],
            )

    def _return(self, quantity, days_ago=10):
        with self.captureOnCommitCallbacks(execute=True):
            return PurchaseReturn.create_return(
                organization=self.org, goods_received_note=GoodsReceivedNote.objects.get(pk=self.grn.pk),
                lines=[{"grn_line_item": self.grn.line_items.first(), "quantity": Decimal(quantity)}],
                reason="Rusak", return_date=self._at(days_ago),
            )

    def _pay(self, invoice):
        with self.captureOnCommitCallbacks(execute=True):
            return SupplierPayment.record(supplier_invoice=invoice, method="cash")

    def _utang(self):
        return Account.objects.get(organization=self.org, code="2001").balance()

    def test_the_payment_is_the_remainder_and_utang_ends_at_zero(self):
        invoice = self._invoice()
        self._return("3.00")
        payment = self._pay(SupplierInvoice.objects.get(pk=invoice.pk))
        self.assertEqual(payment.amount, Decimal("315000.00"))
        self.assertEqual(self._utang(), Decimal("0"))
        cash = Account.objects.get(organization=self.org, code="1001")
        self.assertEqual(cash.balance(), Decimal("-315000.00"))

    def test_the_utang_report_matches_the_ledger_on_every_day(self):
        invoice = self._invoice()
        self._return("3.00", days_ago=10)
        self._pay(SupplierInvoice.objects.get(pk=invoice.pk))
        for days_ago, owed in ((21, "0"), (20, "450000"), (11, "450000"), (10, "315000"), (1, "315000"), (0, "0")):
            as_of = self.today - timedelta(days=days_ago)
            result = reports.reconcile_control_account(self.org, "2001", as_of=as_of)
            self.assertTrue(result["is_reconciled"], (days_ago, result))
            self.assertEqual(result["gl_balance"], Decimal(owed), days_ago)

    def test_ringkasan_and_the_api_show_the_remainder(self):
        invoice = self._invoice()
        self._return("3.00")
        summary = reports.dashboard_financial_summary(self.org)
        self.assertEqual(summary["ap_total_outstanding"], Decimal("315000.00"))
        resp = self.client.get(f"/api/supplier-invoices/{invoice.pk}/")
        data = resp.data["supplier_invoice"]
        self.assertEqual(Decimal(data["amount"]), Decimal("450000.00"))
        self.assertEqual(Decimal(data["returned_value"]), Decimal("135000.00"))
        self.assertEqual(Decimal(data["balance_due"]), Decimal("315000.00"))

    def test_a_return_before_the_invoice_is_not_deducted_again(self):
        """The supplier already billed for 7, not 10."""
        self._return("3.00", days_ago=22)
        invoice = self._invoice("315000.00")
        self.assertEqual(invoice.returned_value(), Decimal("0"))
        self.assertEqual(self._pay(invoice).amount, Decimal("315000.00"))
        self.assertEqual(self._utang(), Decimal("0"))

    def test_returning_everything_settles_the_invoice(self):
        invoice = self._invoice()
        self._return("4.00")
        self._return("6.00")
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, "PAID")
        self.assertEqual(invoice.balance_due(), Decimal("0"))
        self.assertEqual(self._utang(), Decimal("0"))
        self.assertFalse(SupplierPayment.objects.exists())

    def test_a_return_worth_more_than_the_invoice_is_refused(self):
        invoice = self._invoice("100000.00")
        with self.assertRaisesMessage(ValueError, "melebihi sisa utang"):
            self._return("3.00")
        self.assertFalse(PurchaseReturn.objects.exists())
        self.assertEqual(invoice.balance_due(), Decimal("100000.00"))

    def test_two_devices_cannot_both_pay(self):
        invoice = self._invoice()
        first = SupplierInvoice.objects.get(pk=invoice.pk)
        second = SupplierInvoice.objects.get(pk=invoice.pk)
        self._pay(first)
        with self.assertRaises(ValueError):
            self._pay(second)
        self.assertEqual(SupplierPayment.objects.count(), 1)

    def test_a_return_from_a_stale_page_after_payment_is_refused(self):
        invoice = self._invoice()
        stale_grn = GoodsReceivedNote.objects.select_related("supplier_invoice").get(pk=self.grn.pk)
        self._pay(invoice)
        with self.assertRaisesMessage(ValueError, "sudah dibayar"):
            PurchaseReturn.create_return(
                organization=self.org, goods_received_note=stale_grn, reason="Rusak",
                lines=[{"grn_line_item": self.grn.line_items.first(), "quantity": Decimal("1.00")}],
            )

    def test_one_delivery_cannot_be_put_on_two_invoices(self):
        first = GoodsReceivedNote.objects.get(pk=self.grn.pk)
        second = GoodsReceivedNote.objects.get(pk=self.grn.pk)
        common = {
            "organization": self.org, "supplier": self.supplier,
            "amount": Decimal("450000.00"), "invoice_date": self.today,
        }
        SupplierInvoice.record(goods_received_notes=[first], **common)
        with self.assertRaisesMessage(ValueError, "sudah terhubung"):
            SupplierInvoice.record(goods_received_notes=[second], **common)
        self.assertEqual(SupplierInvoice.objects.count(), 1)

    def test_paying_over_http_pays_the_remainder(self):
        invoice = self._invoice()
        self._return("3.00")
        resp = self.client.post(f"/api/supplier-invoices/{invoice.pk}/pay/", {"method": "cash"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(SupplierPayment.objects.get().amount, Decimal("315000.00"))
