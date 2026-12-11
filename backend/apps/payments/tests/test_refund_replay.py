# =============================================================================
# === backend/apps/payments/tests/test_refund_replay.py ===
# =============================================================================
"""
11 Dec 2026 -- end-to-end proof that a FAILED InvoiceRefunded Outbox row
can be replayed into the real refund reversal. Before this date it could
not: InvoiceRefunded was missing from apps/core/events/registry.py.

Same shape as invoicing/tests/test_cancellation_replay.py: pay in full
(real postings), refund WITHOUT running the on_commit dispatch, mark the
row FAILED, run the real replay command, assert the books.
"""
from decimal import Decimal
from io import StringIO

from apps.accounting.models import Account, JournalEntry
from apps.core.models import Outbox
from apps.invoicing.models import Invoice
from django.core.management import call_command

from ..models import Refund
from .test_payments import PaymentsAPITestBase


class InvoiceRefundedReplayTests(PaymentsAPITestBase):

    def test_failed_refund_row_replays_into_the_real_reversal(self):
        with self.captureOnCommitCallbacks(execute=True):
            self._pay(250000, method="cash")
        invoice = Invoice.objects.get(id=self.invoice_id)
        self.assertEqual(invoice.status, "PAID")

        # Refund, but never run the on_commit dispatch.
        Refund.record(invoice=invoice, method="cash", refunded_by=self.owner)
        row = Outbox.objects.get(event_type="InvoiceRefunded")
        self.assertEqual(JournalEntry.objects.filter(event_type="InvoiceRefunded").count(), 0)
        row.mark_failed("simulated handler failure")

        out = StringIO()
        call_command("replay_failed_events", "--confirm", stdout=out)

        row.refresh_from_db()
        self.assertEqual(row.status, Outbox.Status.PROCESSED, out.getvalue())
        reversal = JournalEntry.objects.get(event_type="InvoiceRefunded")
        self.assertEqual(reversal.created_by_id, self.owner.id)

        # Same end state as InvoiceRefundTests' live-dispatch test.
        for code in ("4001", "1201", "1001"):
            self.assertEqual(
                Account.objects.get(organization=self.org, code=code).balance(), Decimal("0.00"),
                f"account {code} must net to zero after pay + replayed refund",
            )
