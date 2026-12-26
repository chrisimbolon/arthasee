"""26 Dec 2026 — Patch B: every posting event decides its date, and an event
whose journal never got posted can always be retried."""
import dataclasses
import uuid
from datetime import timedelta
from io import StringIO

from apps.core.events.bus import default_bus
from apps.core.events.registry import event_class_for
from apps.core.models import OUTBOX_STUCK_AFTER, Outbox
from apps.invoicing.events import InvoiceCancelled
from apps.organizations.models import Organization
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from .test_core import _production_subscriptions

# Things that can only ever happen "now": nobody picks a date for them, so
# occurred_at IS the business date.
HAPPENS_NOW = {
    "PartConsumed", "InvoiceIssued", "InvoiceCancelled", "InvoiceRefunded", "StockOpnameCompleted",
}


class EveryPostingEventDecidesItsDateTests(SimpleTestCase):
    """
    Principle #12 was missed six times (OperatingExpense, QuickPurchase,
    GoodsReceived, then SupplierInvoice, PurchaseReturn and WorkOrder close).
    A new event now has to carry transaction_date or be listed above.
    """

    def test_every_handled_event_has_a_date_or_is_listed(self):
        undecided = []
        for event_type in _production_subscriptions():
            names = {f.name for f in dataclasses.fields(event_class_for(event_type))}
            if ("transaction_date" in names) == (event_type in HAPPENS_NOW):
                undecided.append(event_type)
        self.assertEqual(
            undecided, [],
            "Give each event a transaction_date frozen from the date the person chose, "
            "or add it to HAPPENS_NOW if it can only happen today (never both).",
        )


class StuckPendingReplayTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Stuck Motor", invoice_code="ST")

    def _pending(self, age):
        # on_commit never fires in TestCase: exactly the state a process that
        # died between the commit and the posting leaves behind.
        row = default_bus.publish(InvoiceCancelled(
            organization_id=self.org.id, invoice_id=uuid.uuid4(), issued_event_id=None,
        ))
        Outbox.objects.filter(pk=row.pk).update(created_at=timezone.now() - age)
        return row

    def test_stuck_row_is_replayed_and_a_fresh_one_is_left_alone(self):
        stuck = self._pending(OUTBOX_STUCK_AFTER + timedelta(minutes=1))
        fresh = self._pending(timedelta(seconds=5))
        call_command("replay_failed_events", "--confirm", stdout=StringIO())
        stuck.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(stuck.status, Outbox.Status.PROCESSED)
        self.assertEqual(fresh.status, Outbox.Status.PENDING)
