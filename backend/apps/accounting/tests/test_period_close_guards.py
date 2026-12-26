"""
26 Dec 2026 — Patch B: when a month may be closed (Roadmap #15).

Only after it has ended, never with unposted events in it, and under a lock
that every posting respects. A closed month can never be closed again, so
each of these has to be refused before anything is written.
"""
import uuid
from datetime import date, datetime

from apps.accounting.models import AccountingPeriod, JournalEntry
from apps.accounting.periods import safe_local_date
from apps.core.models import Outbox
from apps.organizations.models import Organization
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from .period_helpers import seed_year


class PeriodCloseGuardTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        seed_year(self.org, 2025)

    def _period(self, year=2025, month=1):
        return AccountingPeriod.objects.get(organization=self.org, year=year, month=month)

    def _event(self, *, status=Outbox.Status.FAILED, chosen=None, occurred_at=None, organization=None):
        return Outbox.objects.create(
            organization=organization or self.org, event_id=uuid.uuid4(), event_type="PaymentReceived",
            payload={"transaction_date": chosen} if chosen else {},
            occurred_at=occurred_at or timezone.now(), status=status,
        )

    def _assert_refused(self, period, message):
        with self.assertRaisesMessage(ValueError, message):
            period.close(closed_by=None)
        period.refresh_from_db()
        self.assertFalse(period.is_closed)
        self.assertIsNone(period.closed_at)
        self.assertFalse(JournalEntry.objects.filter(source=JournalEntry.Source.PERIOD_CLOSING).exists())

    # ── only a month that has ended ──
    def test_the_running_month_cannot_be_closed(self):
        self.org.requires_sequential_period_closing = False
        self.org.save(update_fields=["requires_sequential_period_closing"])
        today = safe_local_date(timezone.now())
        self._assert_refused(self._period(today.year, today.month), "belum berakhir")

    def test_a_month_that_has_ended_can_be_closed(self):
        self._period().close(closed_by=None)
        self.assertTrue(self._period().is_closed)

    # ── nothing left unposted ──
    def test_failed_event_dated_in_the_month_blocks_it(self):
        self._event(chosen="2025-01-10")
        self._event(chosen="2025-01-31")
        self._assert_refused(self._period(), "Ada 2 transaksi")

    def test_pending_event_blocks_too(self):
        self._event(status=Outbox.Status.PENDING, chosen="2025-01-10")
        self._assert_refused(self._period(), "Ada 1 transaksi")

    def test_once_posted_the_month_closes(self):
        event = self._event(chosen="2025-01-10")
        event.mark_processed()
        self._period().close(closed_by=None)
        self.assertTrue(self._period().is_closed)

    def test_events_of_other_months_and_other_shops_do_not_block(self):
        other = Organization.objects.create(name="Bengkel Lain Tutup Buku")
        self._event(chosen="2025-02-01")
        self._event(chosen="2024-12-31")
        self._event(chosen="2025-01-10", organization=other)
        self._period().close(closed_by=None)
        self.assertTrue(self._period().is_closed)

    def test_event_without_a_chosen_date_counts_on_the_shops_local_day(self):
        """31 Jan 18:00 UTC is already 1 Feb in the shop."""
        self._event(occurred_at=datetime.fromisoformat("2025-01-31T18:00:00+00:00"))
        self.assertEqual(self._period(month=1).unposted_event_count(), 0)
        self.assertEqual(self._period(month=2).unposted_event_count(), 1)

    # ── the lock ──
    def test_a_second_close_from_a_stale_copy_is_refused(self):
        """Two tabs, both loaded while the month was open."""
        first, second = self._period(), self._period()
        first.close(closed_by=None)
        with self.assertRaisesMessage(ValueError, "sudah pernah ditutup"):
            second.close(closed_by=None)

    def test_close_locks_the_month_and_postings_share_that_lock(self):
        with CaptureQueriesContext(connection) as queries:
            self._period().close(closed_by=None)
        self.assertTrue(any("FOR NO KEY UPDATE" in q["sql"] for q in queries))

        with CaptureQueriesContext(connection) as queries:
            AccountingPeriod.assert_open_for_posting(self.org, date(2025, 2, 10))
        self.assertTrue(any("FOR SHARE" in q["sql"] for q in queries))
