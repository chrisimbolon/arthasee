# =============================================================================
# === backend/apps/invoicing/tests/test_cancellation_replay.py ===
# =============================================================================
"""
11 Dec 2026 -- end-to-end proof that a FAILED InvoiceCancelled Outbox row
can be replayed into a real reversal. Before this date it could not:
InvoiceCancelled was missing from apps/core/events/registry.py, and the
replay command crashed on it.

Shape: issue an invoice (real posting), cancel it WITHOUT running the
on_commit callbacks -- so the reversal never happens, exactly like a
handler that failed -- mark the row FAILED, run the real
replay_failed_events command, and assert the books.
"""
from decimal import Decimal
from io import StringIO

from apps.accounting.models import Account, JournalEntry
from apps.core.models import Outbox
from apps.inventory.models import PartUsage
from django.core.management import call_command
from rest_framework import status

from .test_invoicing import InvoicingAPITestBase


class InvoiceCancelledReplayTests(InvoicingAPITestBase):

    def _issue_mixed_invoice(self):
        """Same mixed part + labor invoice as InvoiceCancelledEventTests uses."""
        PartUsage.objects.create(
            organization=self.org, service_record=self.service_record, part=self.part,
            quantity=Decimal("1.00"), unit_price_at_time=Decimal("250000.00"),
        )
        create = self.client.post(
            f"/api/service-records/{self.service_record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa Servis Rem", "quantity": 1, "unit_price": 100000}]},
            format="json",
        )
        invoice_id = create.data["invoice"]["id"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "ISSUED"}, format="json")
        return invoice_id

    def test_failed_cancellation_row_replays_into_a_real_reversal(self):
        invoice_id = self._issue_mixed_invoice()
        self.assertEqual(JournalEntry.objects.filter(event_type="InvoiceIssued").count(), 1)

        # Cancel, but never run the on_commit dispatch: the reversal does
        # not happen -- the state a failed handler leaves behind.
        resp = self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "CANCELLED"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        row = Outbox.objects.get(event_type="InvoiceCancelled")
        self.assertEqual(JournalEntry.objects.filter(event_type="InvoiceCancelled").count(), 0)
        row.mark_failed("simulated handler failure")

        out = StringIO()
        call_command("replay_failed_events", "--confirm", stdout=out)

        row.refresh_from_db()
        self.assertEqual(row.status, Outbox.Status.PROCESSED, out.getvalue())
        reversal = JournalEntry.objects.get(event_type="InvoiceCancelled")
        self.assertEqual(reversal.reference_event_id, row.event_id)
        self.assertEqual(reversal.created_by_id, self.owner.id)

        for code in ("1201", "4001", "4002"):
            self.assertEqual(
                Account.objects.get(organization=self.org, code=code).balance(), Decimal("0.00"),
                f"account {code} must net to zero after issue + replayed reversal",
            )

    def test_replaying_twice_does_not_double_reverse(self):
        invoice_id = self._issue_mixed_invoice()
        self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "CANCELLED"}, format="json")
        row = Outbox.objects.get(event_type="InvoiceCancelled")
        row.mark_failed("simulated handler failure")

        call_command("replay_failed_events", "--confirm", stdout=StringIO())
        # Force it back to FAILED and replay again -- the reversal must
        # still exist exactly once.
        row.refresh_from_db()
        row.mark_failed("forced second replay")
        call_command("replay_failed_events", "--confirm", stdout=StringIO())

        self.assertEqual(JournalEntry.objects.filter(event_type="InvoiceCancelled").count(), 1)
        self.assertEqual(
            Account.objects.get(organization=self.org, code="1201").balance(), Decimal("0.00"),
        )
