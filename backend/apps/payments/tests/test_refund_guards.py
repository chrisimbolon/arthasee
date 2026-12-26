"""
26 Dec 2026 — Patch C: a refund follows the same rules as a payment.

One refund per invoice even from two devices, never into a closed month, dated
on the day chosen, and refused (until the tax treatment is agreed with Pak
Holan) when the customer withheld PPh 23.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from apps.accounting.models import (Account, AccountingPeriod, JournalEntry,
                                    JournalLine)
from apps.accounting.periods import safe_local_date
from apps.accounting.tests.period_helpers import seed_periods_covering
from apps.invoicing.models import Invoice
from django.utils import timezone

from ..models import Refund
from .test_payments import PaymentsAPITestBase


class RefundGuardTests(PaymentsAPITestBase):

    def setUp(self):
        super().setUp()
        self.today = safe_local_date(timezone.now())
        self.earlier = self.today - timedelta(days=40)  # always an earlier month
        seed_periods_covering(self.org, self.today - timedelta(days=70))

    def _paid(self, **extra):
        with self.captureOnCommitCallbacks(execute=True):
            self._pay(250000, **extra)
        invoice = Invoice.objects.get(id=self.invoice_id)
        self.assertEqual(invoice.status, "PAID")
        return invoice

    def _earlier_noon(self):
        return timezone.make_aware(datetime(self.earlier.year, self.earlier.month, self.earlier.day, 12, 0))

    def test_two_devices_cannot_both_refund(self):
        first = self._paid()
        second = Invoice.objects.get(id=self.invoice_id)
        Refund.record(invoice=first, method="cash")
        with self.assertRaises(ValueError):
            Refund.record(invoice=second, method="cash")
        self.assertEqual(Refund.objects.count(), 1)

    def test_a_refund_into_a_closed_month_is_refused_and_changes_nothing(self):
        invoice = self._paid()
        AccountingPeriod.objects.filter(
            organization=self.org, start_date__lte=self.earlier, end_date__gte=self.earlier,
        ).update(is_closed=True)
        with self.assertRaisesMessage(ValueError, "ditutup"):
            Refund.record(invoice=invoice, method="cash", refunded_at=self._earlier_noon())
        self.assertFalse(Refund.objects.exists())
        self.assertEqual(Invoice.objects.get(id=self.invoice_id).status, "PAID")

    def test_a_refund_posts_on_the_day_chosen(self):
        invoice = self._paid()
        with self.captureOnCommitCallbacks(execute=True):
            Refund.record(invoice=invoice, method="cash", refunded_at=self._earlier_noon())
        self.assertEqual(JournalEntry.objects.get(event_type="InvoiceRefunded").posting_date, self.earlier)

    def test_a_future_refund_is_refused(self):
        with self.assertRaisesMessage(ValueError, "Tanggal Refund"):
            Refund.record(invoice=self._paid(), refunded_at=timezone.now() + timedelta(days=1))

    def test_a_refund_with_pph23_withheld_is_refused_for_now(self):
        """The customer paid 200.000 + 50.000 withheld; 250.000 must not go out."""
        invoice = self._paid(pph23_withheld_amount="50000")
        with self.assertRaisesMessage(ValueError, "PPh 23"):
            Refund.record(invoice=invoice, method="cash")
        self.assertFalse(Refund.objects.exists())
        self.assertEqual(Account.objects.get(organization=self.org, code="1001").balance(), Decimal("200000.00"))


class CorrectOnceTests(PaymentsAPITestBase):

    def test_two_devices_cannot_both_reverse_the_same_entry(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._pay(250000)
        first = JournalEntry.objects.get(event_type="PaymentReceived")
        second = JournalEntry.objects.get(pk=first.pk)
        lines = [
            {"account": line.account, "debit": line.debit_amount} if line.debit_amount
            else {"account": line.account, "credit": line.credit_amount}
            for line in JournalLine.objects.filter(journal_entry=first).select_related("account")
        ]
        kwargs = {
            "corrected_lines": lines, "posting_date": safe_local_date(timezone.now()),
            "reason": "Salah input", "created_by": self.owner,
        }
        JournalEntry.correct(original=first, **kwargs)
        with self.assertRaisesMessage(ValueError, "sudah pernah dibalik"):
            JournalEntry.correct(original=second, **kwargs)
        self.assertEqual(first.reversed_by.count(), 1)
