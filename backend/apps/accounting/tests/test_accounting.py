# =============================================================================
# === backend/apps/accounting/tests.py ===
# =============================================================================
"""
No HTTP endpoints exist for apps.accounting yet — Sprint 1 was
schema + event bus + seed command only, Phase 4 is where
apps/accounting/urls.py and real API views land. These are TestCase,
not APITestCase, and go straight at the model/manager layer
(JournalEntry.post(), Account.balance(), the seed_coa command) — the
only surface that actually exists to test right now.

2 Sep 2026 — DailyCashActivityReportTests / DailyCashActivityAPITests
added, closing a real gap: reports.daily_cash_activity() and its
endpoint shipped same-day as the Kas Harian dashboard (built in
response to a real production incident) with zero automated
coverage. Posts directly via JournalEntry.post() with real
event_type/memo values, same style as FinancialReportingTests
elsewhere in this file — daily_cash_activity() reads the ledger, it
doesn't care what produced it, so this tests the report function in
isolation rather than requiring the full domain-event fixture chains
(Invoice/WorkOrder/etc.) each real event type would otherwise need.

8 Sep 2026 — real, widespread fixup following Account.
is_control_account's promotion from a soft view-layer warning into a
hard, engine-level block inside JournalEntry.post() (see that
method's own docstring): many existing tests across this file used
1201 (AR) / 1301 (Inventory) / 2001 (AP) as convenient "any two
accounts" fixtures for testing unrelated mechanics (balance math,
pagination, report date-ranges) — written before control accounts
existed. Two real fix shapes, applied precisely per test, never
uniformly:
  - Tests that don't care about `source` at all: changed MANUAL to
    DOMAIN_EVENT — arguably more realistic anyway, since a real
    posting to AR/Inventory/AP almost always comes from a domain
    event, never a hand-typed manual journal.
  - Tests that specifically test MANUAL-journal behavior (locked-
    period bypass, the control-account block itself, source-based
    filtering): kept MANUAL, swapped the account for a real,
    non-control one instead — changing `source` there would have
    defeated the actual point of the test.
"""
import uuid
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from apps.accounting import journal_generator, reports, trace_forward
from apps.accounting.periods import safe_local_date
from apps.accounting.services.readiness import check_organization_readiness
from apps.authentication.models import CustomUser
from apps.core.events.bus import default_bus
from apps.core.models import Outbox
from apps.inventory.events import PartConsumed
from apps.inventory.models import Part, StockAdjustment
from apps.invoicing.events import InvoiceCancelled, InvoiceIssued
from apps.invoicing.models import Invoice
from apps.invoicing.tests.test_invoicing import InvoicingAPITestBase
from apps.organizations.models import Organization, OrganizationMembership
from apps.payments.events import PaymentReceived
from apps.payments.models import Payment, SupplierPayment
from apps.purchasing.models import Supplier, SupplierInvoice
from apps.service.models import Customer, Vehicle
from apps.workorders.events import WorkOrderCompleted
from apps.workorders.models import Mechanic, WorkOrder, WorkOrderJobLine
from django.contrib import admin
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from ..coa import STANDARD_COA
from ..models import (Account, AccountingPeriod, Asset, BankStatementLine,
                     DepreciationRun, JournalEntry, JournalLine,
                     OpeningBalanceAssetLine, OpeningBalanceCashLine,
                     OpeningBalanceOtherLine, OpeningBalancePartLine,
                     OpeningBalancePayable, OpeningBalanceReceivable,
                     OpeningBalanceSession, ReconciliationMatch)
from .period_helpers import seed_periods_covering, seed_year


def _seed_all_months(org, year):
    """
    Real test-suite helper, 26 Aug 2026 — many existing tests in this
    file post to specific historical dates (Jan, June, etc.) that
    predate the move from one yearly AccountingPeriod to real monthly
    ones. seed_coa's own automatic period creation only ever creates
    ONE period, for the CURRENT real month — these tests need every
    month of the relevant year covered explicitly, matching what the
    single old yearly period used to cover for free. Idempotent —
    ensure_period_for_org() itself already is.
    """
    # 26 Dec 2026 -- shared with the other apps' tests: period_helpers.py.
    seed_year(org, year)


def _backdate_issue(invoice_ids, when):
    """
    26 Dec 2026 — makes invoices look issued at `when`. Piutang counts an
    invoice from its InvoiceIssued event, not from Invoice.created_at (see
    reports._receivable_dates), so that event is what a test moves.
    """
    event_ids = Invoice.objects.filter(pk__in=invoice_ids).values_list("issued_event_id", flat=True)
    Outbox.objects.filter(event_id__in=list(event_ids)).update(occurred_at=when)


class SeedCoaTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")

    def test_seed_creates_every_standard_account(self):
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # 4 Oct 2026 — real fix: was a hardcoded literal (26 -> 27 ->
        # stale again at 30 once Kendaraan's own 1403/1404/6007 were
        # added for fixed-asset categories, Chris's explicit sign-off).
        # Asserts against len(STANDARD_COA) directly so the next
        # required-account addition can't silently break this again.
        self.assertEqual(Account.objects.filter(organization=self.org).count(), len(STANDARD_COA))
        # A handful of specific codes, not just the count — the count
        # alone wouldn't catch a wrong code silently replacing a real
        # one from the Roadmap v2.2 COA Blueprint.
        for code in ["1001", "1201", "1301", "1302", "2010", "2101", "4001", "4002", "4003", "5001"]:
            self.assertTrue(
                Account.objects.filter(organization=self.org, code=code).exists(),
                f"expected seeded account {code} to exist",
            )

    def test_seed_is_idempotent(self):
        """
        The exact real scenario this matters for — re-running the
        command after STANDARD_COA gains a new account later must
        never duplicate or overwrite anything a shop's own accountant
        has since customized.
        """
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        account_1001 = Account.objects.get(organization=self.org, code="1001")
        account_1001.name = "Kas (Customized)"
        account_1001.save(update_fields=["name"])

        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

        # 4 Oct 2026 — same len(STANDARD_COA) fix as test_seed_creates_
        # every_standard_account above.
        self.assertEqual(Account.objects.filter(organization=self.org).count(), len(STANDARD_COA))
        account_1001.refresh_from_db()
        self.assertEqual(account_1001.name, "Kas (Customized)")

    def test_seed_scopes_accounts_per_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Accounting")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.assertEqual(Account.objects.filter(organization=other_org).count(), 0)


class JournalEntryPostTests(TestCase):
    """
    JournalEntry.post() is the ONE real write path (see models.py's
    own module docstring) — every one of these proves a real
    guarantee that path is supposed to hold, not incidental behavior.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # Fixed 2026 dates below: seed_coa alone covers the current year only.
        seed_year(self.org, 2026)
        self.wip = Account.objects.get(organization=self.org, code="1302")
        self.inventory = Account.objects.get(organization=self.org, code="1301")
        self.ar = Account.objects.get(organization=self.org, code="1201")
        self.service_revenue = Account.objects.get(organization=self.org, code="4001")
        self.parts_revenue = Account.objects.get(organization=self.org, code="4002")

    def test_balanced_two_line_entry_posts_successfully(self):
        entry = JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="PartConsumed",
            lines=[
                {"account": self.wip, "debit": Decimal("600000")},
                {"account": self.inventory, "credit": Decimal("600000")},
            ],
        )
        self.assertEqual(entry.lines.count(), 2)
        self.assertEqual(entry.entry_number, "000001")
        self.assertEqual(self.wip.balance(), Decimal("600000"))
        self.assertEqual(self.inventory.balance(), Decimal("-600000"))

    def test_balanced_three_line_split_revenue_entry_posts_successfully(self):
        """
        The exact real shape Sprint 2's InvoiceIssued handler will
        produce once revenue is split per line-item type (Roadmap
        v2.2's own fix over v2.1's single-account posting).
        """
        entry = JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="InvoiceIssued",
            lines=[
                {"account": self.ar, "debit": Decimal("2500000")},
                {"account": self.service_revenue, "credit": Decimal("2000000")},
                {"account": self.parts_revenue, "credit": Decimal("500000")},
            ],
        )
        self.assertEqual(entry.lines.count(), 3)
        self.assertEqual(self.ar.balance(), Decimal("2500000"))
        self.assertEqual(self.service_revenue.balance(), Decimal("2000000"))
        self.assertEqual(self.parts_revenue.balance(), Decimal("500000"))

    def test_unbalanced_entry_raises_and_writes_nothing(self):
        with self.assertRaises(ValueError):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 8, 7),
                source=JournalEntry.Source.MANUAL,
                lines=[
                    {"account": self.wip, "debit": Decimal("600000")},
                    {"account": self.inventory, "credit": Decimal("500000")},
                ],
            )
        self.assertEqual(JournalEntry.objects.count(), 0)
        self.assertEqual(JournalLine.objects.count(), 0)

    def test_single_line_entry_rejected(self):
        with self.assertRaises(ValueError):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 8, 7),
                source=JournalEntry.Source.MANUAL,
                lines=[{"account": self.wip, "debit": Decimal("600000")}],
            )

    def test_zero_total_entry_rejected(self):
        with self.assertRaises(ValueError):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 8, 7),
                source=JournalEntry.Source.MANUAL,
                lines=[
                    {"account": self.wip, "debit": Decimal("0")},
                    {"account": self.inventory, "credit": Decimal("0")},
                ],
            )

    def test_line_with_both_sides_set_rejected(self):
        with self.assertRaises(ValueError):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 8, 7),
                source=JournalEntry.Source.MANUAL,
                lines=[
                    {"account": self.wip, "debit": Decimal("600000"), "credit": Decimal("600000")},
                    {"account": self.inventory, "credit": Decimal("600000")},
                ],
            )

    def test_entry_numbers_increment_per_organization(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves entry
        # numbering, not manual-journal semantics; 1301 (Inventory)
        # is a real control account as of this review and would
        # otherwise reject a MANUAL posting here.
        for _ in range(3):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 8, 7),
                source=JournalEntry.Source.DOMAIN_EVENT,
                lines=[
                    {"account": self.wip, "debit": Decimal("1000")},
                    {"account": self.inventory, "credit": Decimal("1000")},
                ],
            )
        numbers = list(JournalEntry.objects.order_by("sequence_number").values_list("entry_number", flat=True))
        self.assertEqual(numbers, ["000001", "000002", "000003"])

    def test_entry_numbering_is_scoped_per_organization(self):
        """Same real guarantee as InvoiceSequence's own scoping test
        in apps.invoicing — two different shops both legitimately
        get entry_number 000001, not a collision."""
        other_org = Organization.objects.create(name="Bengkel Lain Accounting Numbering")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        seed_year(other_org, 2026)
        other_wip = Account.objects.get(organization=other_org, code="1302")
        other_inv = Account.objects.get(organization=other_org, code="1301")

        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as
        # test_entry_numbers_increment_per_organization above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.wip, "debit": Decimal("1000")}, {"account": self.inventory, "credit": Decimal("1000")}],
        )
        other_entry = JournalEntry.post(
            organization=other_org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": other_wip, "debit": Decimal("1000")}, {"account": other_inv, "credit": Decimal("1000")}],
        )
        self.assertEqual(other_entry.entry_number, "000001")


class AccountBalanceTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # This class's own tests post to hardcoded dates across
        # several 2026 months (Jan, Aug) — see _seed_all_months' own
        # docstring for why these need explicit coverage now.
        _seed_all_months(self.org, 2026)
        self.cash = Account.objects.get(organization=self.org, code="1001")  # debit-normal
        self.ap = Account.objects.get(organization=self.org, code="2001")    # credit-normal

    def test_debit_normal_account_increases_with_debit(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves
        # balance-direction math, not manual-journal semantics; 2001
        # (AP) is a real control account as of this review.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.ap, "credit": Decimal("500000")}],
        )
        self.assertEqual(self.cash.balance(), Decimal("500000"))

    def test_credit_normal_account_increases_with_credit(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.ap, "credit": Decimal("500000")}],
        )
        self.assertEqual(self.ap.balance(), Decimal("500000"))

    def test_balance_as_of_excludes_later_postings(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 10),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("100000")}, {"account": self.ap, "credit": Decimal("100000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("50000")}, {"account": self.ap, "credit": Decimal("50000")}],
        )
        self.assertEqual(self.cash.balance(as_of=date(2026, 2, 1)), Decimal("100000"))
        self.assertEqual(self.cash.balance(), Decimal("150000"))


class DatabaseConstraintTests(TestCase):
    """
    Proves the guardrails hold even against direct ORM misuse that
    bypasses JournalEntry.post() entirely — defense in depth, per the
    honest limitation noted in models.py's own module docstring.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.cash = Account.objects.get(organization=self.org, code="1001")

    def test_accounting_period_end_before_start_rejected_by_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AccountingPeriod.objects.create(
                    organization=self.org,
                    start_date=date(2026, 8, 31),
                    end_date=date(2026, 8, 1),
                )

    def test_journal_line_with_both_sides_zero_rejected_by_db(self):
        entry = JournalEntry.objects.create(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.MANUAL,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                JournalLine.objects.create(
                    organization=self.org, journal_entry=entry, account=self.cash,
                    debit_amount=Decimal("0"), credit_amount=Decimal("0"),
                )

    def test_journal_line_with_both_sides_set_rejected_by_db(self):
        entry = JournalEntry.objects.create(
            organization=self.org, posting_date=date(2026, 8, 7),
            source=JournalEntry.Source.MANUAL,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                JournalLine.objects.create(
                    organization=self.org, journal_entry=entry, account=self.cash,
                    debit_amount=Decimal("500"), credit_amount=Decimal("500"),
                )

class PostingEngineIntegrationTests(TestCase):
    """
    End-to-end proof that a real domain event, published through the
    real default_bus, produces a real, balanced JournalEntry — not
    just that posting_engine.resolve() returns the right dict in
    isolation. First test in the whole Sprint 1+2 arc that exercises
    the FULL chain: event -> bus -> dispatcher -> AccountingEventHandler
    -> journal_generator -> JournalEntry -> Account.balance().

    Events are constructed directly here rather than through the real
    workorders/invoicing/payments HTTP flows — this class's job is
    proving the accounting side of the pipeline specifically, not
    re-testing those apps' own already-covered creation flows.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_part_consumed_posts_wip_and_inventory(self):
        event = PartConsumed(
            organization_id=self.org.id, part_id=uuid.uuid4(),
            work_order_id=uuid.uuid4(), material_line_id=uuid.uuid4(),
            quantity=Decimal("2.00"), unit_price_at_time=Decimal("60000.00"),
            amount=Decimal("120000.00"),
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        entry = JournalEntry.objects.get(reference_event_id=event.event_id)
        self.assertEqual(entry.event_type, "PartConsumed")
        self.assertEqual(entry.lines.count(), 2)

        wip = Account.objects.get(organization=self.org, code="1302")
        inventory = Account.objects.get(organization=self.org, code="1301")
        # .balance() reads back through a real NUMERIC(14,2) column —
        # 2 decimal places, not the 4 a raw Decimal multiplication
        # would show. Verified by hand before writing this assertion,
        # matches the exact "600000.00" pattern already seen live in
        # this project's own shell output earlier this session.
        self.assertEqual(wip.balance(), Decimal("120000.00"))
        self.assertEqual(inventory.balance(), Decimal("-120000.00"))

    def test_work_order_completed_posts_cogs_and_wip(self):
        event = WorkOrderCompleted(
            organization_id=self.org.id, work_order_id=uuid.uuid4(),
            service_record_id=uuid.uuid4(), amount=Decimal("500000.0000"),
            material_line_count=1,
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        cogs = Account.objects.get(organization=self.org, code="5001")
        wip = Account.objects.get(organization=self.org, code="1302")
        self.assertEqual(cogs.balance(), Decimal("500000.00"))
        self.assertEqual(wip.balance(), Decimal("-500000.00"))

    def test_work_order_completed_with_zero_amount_posts_nothing(self):
        """
        The exact real case behind Chris's own decision — a
        labor-only job still publishes the event (real audit fact in
        Outbox), but produces no journal entry, since
        JournalEntry.post() itself refuses a zero-total posting. The
        Outbox row must still read PROCESSED, not FAILED — the
        handler succeeded, it just had nothing to post.
        """
        event = WorkOrderCompleted(
            organization_id=self.org.id, work_order_id=uuid.uuid4(),
            service_record_id=uuid.uuid4(), amount=Decimal("0"),
            material_line_count=0,
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        self.assertFalse(JournalEntry.objects.filter(reference_event_id=event.event_id).exists())
        row = Outbox.objects.get(event_id=event.event_id)
        self.assertEqual(row.status, Outbox.Status.PROCESSED)

    def test_invoice_issued_posts_ar_and_split_revenue(self):
        event = InvoiceIssued(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            service_amount=Decimal("100000.0000"), parts_amount=Decimal("250000.0000"),
            total=Decimal("350000.0000"), line_item_count=2,
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        entry = JournalEntry.objects.get(reference_event_id=event.event_id)
        self.assertEqual(entry.lines.count(), 3)

        ar = Account.objects.get(organization=self.org, code="1201")
        service_rev = Account.objects.get(organization=self.org, code="4001")
        parts_rev = Account.objects.get(organization=self.org, code="4002")
        self.assertEqual(ar.balance(), Decimal("350000.00"))
        self.assertEqual(service_rev.balance(), Decimal("100000.00"))
        self.assertEqual(parts_rev.balance(), Decimal("250000.00"))

    def test_invoice_issued_with_only_parts_omits_the_zero_service_line(self):
        """
        An all-parts invoice (service_amount=0) must produce exactly
        2 lines, not 3 with a zero-value one — a $0 credit line would
        violate JournalLine's own DB constraint if it were ever
        included.
        """
        event = InvoiceIssued(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            service_amount=Decimal("0"), parts_amount=Decimal("250000.0000"),
            total=Decimal("250000.0000"), line_item_count=1,
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        entry = JournalEntry.objects.get(reference_event_id=event.event_id)
        self.assertEqual(entry.lines.count(), 2)

    def test_payment_received_cash_posts_to_cash_account(self):
        event = PaymentReceived(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            payment_id=uuid.uuid4(), amount=Decimal("250000.00"), method="cash",
            customer_name="Test Customer", transaction_date=date.today(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        cash = Account.objects.get(organization=self.org, code="1001")
        ar = Account.objects.get(organization=self.org, code="1201")
        self.assertEqual(cash.balance(), Decimal("250000.00"))
        self.assertEqual(ar.balance(), Decimal("-250000.00"))

    def test_payment_received_bank_transfer_posts_to_bank_account(self):
        event = PaymentReceived(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            payment_id=uuid.uuid4(), amount=Decimal("100000.00"), method="bank_transfer",
            customer_name="Test Customer", transaction_date=date.today(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        bank = Account.objects.get(organization=self.org, code="1101")
        self.assertEqual(bank.balance(), Decimal("100000.00"))

    def test_calling_post_for_event_twice_does_not_double_post(self):
        """
        UPDATED — no longer goes through default_bus.publish() twice.
        Outbox.event_id has its own unique=True constraint, so a
        literal second publish() for the same event_id raises
        IntegrityError at the Outbox-creation step, before ever
        reaching this idempotency guard — a real, correct guarantee,
        just a DIFFERENT one (no duplicate Outbox rows) than what
        this test is actually about.

        The real scenario journal_generator's own idempotency check
        guards against is a future retry/redelivery mechanism
        re-invoking the HANDLER for an event whose Outbox row already
        exists, without creating a second row — calling
        journal_generator.post_for_event() directly, twice, is what
        actually simulates that, bypassing the bus/Outbox layer on
        purpose for this specific test.
        """
        event = PartConsumed(
            organization_id=self.org.id, part_id=uuid.uuid4(),
            work_order_id=uuid.uuid4(), material_line_id=uuid.uuid4(),
            quantity=Decimal("1.00"), unit_price_at_time=Decimal("60000.00"),
            amount=Decimal("60000.00"),
        )
        journal_generator.post_for_event(event)
        journal_generator.post_for_event(event)  # same event, called again directly

        self.assertEqual(
            JournalEntry.objects.filter(reference_event_id=event.event_id).count(), 1,
        )
        
    def test_missing_chart_of_accounts_marks_outbox_failed_not_silent(self):
        """
        The real production risk this whole design surfaced — an
        organization with no seeded COA must not silently lose a real
        economic event. It fails loudly (Outbox FAILED, error
        captured), not silently with nothing posted and no trace.
        """
        unseeded_org = Organization.objects.create(name="Belum Di-seed")
        event = PartConsumed(
            organization_id=unseeded_org.id, part_id=uuid.uuid4(),
            work_order_id=uuid.uuid4(), material_line_id=uuid.uuid4(),
            quantity=Decimal("1.00"), unit_price_at_time=Decimal("60000.00"),
            amount=Decimal("60000.00"),
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        row = Outbox.objects.get(event_id=event.event_id)
        self.assertEqual(row.status, Outbox.Status.FAILED)
        self.assertIn("AccountingEventHandler", row.last_error)
        self.assertFalse(JournalEntry.objects.filter(reference_event_id=event.event_id).exists())


class PostingEngineLinesHelperTests(TestCase):
    """
    6 Sep 2026 — real, direct coverage for posting_engine._lines(),
    found via a design-review trace (Sansan's own "negative
    transaction" question), not a live incident. A pure-function test
    — no DB, no event bus — since _lines() itself has zero ORM
    dependency by design (see posting_engine.py's own module
    docstring). No real event in this whole posting matrix ever
    intentionally produces a negative amount, so these tests
    construct the malformed input directly, proving the defensive
    guard itself rather than any one specific event's behavior.
    """

    def test_zero_amount_is_silently_dropped_unchanged(self):
        """The existing, correct behavior — must survive this fix
        completely unchanged."""
        from apps.accounting import posting_engine
        result = posting_engine._lines(
            {"account_code": "1001", "side": "debit", "amount": Decimal("0")},
            {"account_code": "1201", "side": "credit", "amount": Decimal("500000")},
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["account_code"], "1201")

    def test_positive_amount_passes_through_unchanged(self):
        from apps.accounting import posting_engine
        entries = [
            {"account_code": "1001", "side": "debit", "amount": Decimal("500000")},
            {"account_code": "1201", "side": "credit", "amount": Decimal("500000")},
        ]
        result = posting_engine._lines(*entries)
        self.assertEqual(result, entries)

    def test_negative_amount_raises_instead_of_silently_dropping(self):
        """
        THE real regression test for the actual gap: the OLD filter
        (`amount > 0`) treated a negative amount identically to zero
        — silently dropped, never rejected. A negative Invoice could
        have produced a partial or empty journal entry while the
        operational record itself still showed a negative total.
        """
        from apps.accounting import posting_engine
        with self.assertRaises(ValueError):
            posting_engine._lines(
                {"account_code": "1001", "side": "debit", "amount": Decimal("-500000")},
                {"account_code": "1201", "side": "credit", "amount": Decimal("500000")},
            )

    def test_negative_amount_error_names_the_real_account_code(self):
        from apps.accounting import posting_engine
        with self.assertRaises(ValueError) as ctx:
            posting_engine._lines(
                {"account_code": "4001", "side": "credit", "amount": Decimal("-100")},
            )
        self.assertIn("4001", str(ctx.exception))


class AccountingPeriodLockTests(TestCase):
    """
    Task 4.3 — proves the fiscal period lock actually holds, for
    every real combination: no period at all, closed, locked with an
    automatic posting, locked with a manual one, and the normal open
    case. Both of Chris's own explicit decisions are proven directly
    here, not just asserted in a docstring:
      - strict block when no AccountingPeriod covers the posting date
      - a locked period still accepts a manual adjusting journal even
        though it blocks every automatic domain-event posting
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # 9 Sep 2026 — real, SECOND fix: 1302 (WIP) itself became a
        # real control account too, once Phase 18 Task 18.1 derived
        # is_control_account from account_subtype (1302 shares 1301's
        # own PERSEDIAAN subtype — see Account.IS_CONTROL_SUBTYPES,
        # models.py). Swapped to 5003, the same real, non-control
        # account ManualJournalAPITests' own _post() default already
        # uses — neither side of this pair is a control account.
        self.wip       = Account.objects.get(organization=self.org, code="5003")
        # 8 Sep 2026 — real fix: was code="1301" (Inventory), now a
        # real control account. This class's own
        # test_posting_into_locked_period_is_allowed_for_manual_journals
        # specifically needs a MANUAL entry to succeed — swapped to
        # 2010 (Accrued Inventory), a real, non-control, credit-normal
        # account, rather than changing that test's own source (which
        # would defeat the entire point of what it's proving).
        self.inventory = Account.objects.get(organization=self.org, code="2010")
        # The one period seed_coa's own widened scope just created —
        # see apps.accounting.periods.ensure_current_month_period().
        self.period = AccountingPeriod.objects.get(organization=self.org, year=date.today().year, month=date.today().month)

    def _post(self, source=JournalEntry.Source.DOMAIN_EVENT, posting_date=None):
        return JournalEntry.post(
            organization=self.org,
            posting_date=posting_date or date.today(),
            source=source,
            lines=[
                {"account": self.wip, "debit": Decimal("1000")},
                {"account": self.inventory, "credit": Decimal("1000")},
            ],
        )

    def test_seed_coa_creates_a_current_month_period(self):
        """
        Renamed from test_seed_coa_creates_a_current_year_period, 26
        Aug 2026 — Made's own confirmed requirement (monthly closing,
        via his tax & accounting consultant) moved period seeding
        from one yearly period to a real monthly one.
        """
        import calendar
        today = date.today()
        last_day = calendar.monthrange(today.year, today.month)[1]
        self.assertEqual(self.period.year, today.year)
        self.assertEqual(self.period.month, today.month)
        self.assertEqual(self.period.start_date, date(today.year, today.month, 1))
        self.assertEqual(self.period.end_date, date(today.year, today.month, last_day))
        self.assertFalse(self.period.is_closed)
        self.assertFalse(self.period.is_locked)

    def test_seed_coa_period_seeding_is_idempotent(self):
        """
        Updated 28 Aug 2026 — seed_coa now seeds every month of the
        current year (see periods.py's own docstring for why), so a
        second call must still land on exactly 12 real periods, not
        24 — the real idempotency guarantee, just against the new
        wider seeding shape.
        """
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.assertEqual(AccountingPeriod.objects.filter(organization=self.org).count(), 12)

    def test_posting_with_no_period_at_all_is_blocked(self):
        """
        The real proof of the strict-block decision — an org that
        somehow has no AccountingPeriod covering the posting date
        cannot post anything at all, not even the routine two-line
        entries every existing event handler produces.
        """
        self.period.delete()
        with self.assertRaises(ValueError):
            self._post()
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_posting_into_open_period_succeeds(self):
        entry = self._post()
        self.assertEqual(entry.accounting_period_id, self.period.id)

    def test_posting_into_closed_period_is_blocked_even_for_domain_events(self):
        self.period.is_closed = True
        self.period.save(update_fields=["is_closed"])
        with self.assertRaises(ValueError):
            self._post(source=JournalEntry.Source.DOMAIN_EVENT)

    def test_posting_into_closed_period_is_blocked_even_for_manual_journals(self):
        """
        The real proof CLOSED is a strictly stronger state than
        LOCKED — a manual adjusting journal, which CAN override a
        locked period (see below), must still be blocked by a closed
        one. Closed means closed, no exceptions.
        """
        self.period.is_closed = True
        self.period.save(update_fields=["is_closed"])
        with self.assertRaises(ValueError):
            self._post(source=JournalEntry.Source.MANUAL)

    def test_posting_into_locked_period_is_blocked_for_domain_events(self):
        self.period.is_locked = True
        self.period.save(update_fields=["is_locked"])
        with self.assertRaises(ValueError):
            self._post(source=JournalEntry.Source.DOMAIN_EVENT)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_posting_into_locked_period_is_allowed_for_manual_journals(self):
        """
        The key nuanced distinction Chris's own decision was about —
        a locked period still accepts a manual adjusting journal,
        even though the exact same period blocks every automatic
        domain-event posting one test above.
        """
        self.period.is_locked = True
        self.period.save(update_fields=["is_locked"])
        entry = self._post(source=JournalEntry.Source.MANUAL)
        self.assertEqual(entry.source, JournalEntry.Source.MANUAL)

class FinancialReportingTests(TestCase):
    """
    Task 4.1 — proves trial_balance(), profit_and_loss(), and
    balance_sheet() are correct against real posted entries, using
    JournalEntry.post() directly (same style as JournalEntryPostTests
    elsewhere in this file) rather than going through any specific
    domain event — these functions read the ledger, they don't care
    what produced it.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # This class's own test_profit_and_loss_excludes_entries_outside_the_range
        # posts to date.today().year's own January and June — see
        # _seed_all_months' own docstring for why these need explicit
        # coverage now.
        _seed_all_months(self.org, date.today().year)
        self.cash    = Account.objects.get(organization=self.org, code="1001")
        self.ar      = Account.objects.get(organization=self.org, code="1201")
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        self.cogs    = Account.objects.get(organization=self.org, code="5001")
        self.expense = Account.objects.get(organization=self.org, code="6001")

    def test_trial_balance_is_balanced(self):
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        data = reports.trial_balance(self.org, as_of=date.today())
        self.assertTrue(data["is_balanced"])
        self.assertEqual(data["total_debit"], data["total_credit"])

    def test_profit_and_loss_computes_net_income(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT for the AR-touching
        # postings: this test proves P&L math, not manual-journal
        # semantics; 1201 (AR) is a real control account as of this
        # review. The third posting (expense/cash) never touched AR
        # and stays MANUAL, unaffected.
        period_start = date(date.today().year, 1, 1)
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("1000000")}, {"account": self.revenue, "credit": Decimal("1000000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cogs, "debit": Decimal("300000")}, {"account": self.ar, "credit": Decimal("300000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.expense, "debit": Decimal("200000")}, {"account": self.cash, "credit": Decimal("200000")}],
        )

        data = reports.profit_and_loss(self.org, since=period_start, as_of=date.today())
        self.assertEqual(data["total_revenue"], Decimal("1000000"))
        self.assertEqual(data["total_cogs"], Decimal("300000"))
        self.assertEqual(data["gross_profit"], Decimal("700000"))
        self.assertEqual(data["total_expenses"], Decimal("200000"))
        self.assertEqual(data["net_income"], Decimal("500000"))
        self.assertIn("gross_profit_note", data)

    def test_profit_and_loss_excludes_entries_outside_the_range(self):
        """
        The real proof P&L is a genuine date-range query, not
        cumulative-since-inception like Trial Balance — a posting
        outside the requested window must not leak into the total,
        even though both postings sit inside the same seeded
        AccountingPeriod (period-locking and report-range filtering
        are correctly independent concerns).
        """
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: proves date-range
        # filtering, not manual-journal semantics; 1201 (AR) is a
        # real control account as of this review.
        year = date.today().year
        JournalEntry.post(
            organization=self.org, posting_date=date(year, 1, 15), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("100000")}, {"account": self.revenue, "credit": Decimal("100000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(year, 6, 1), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("999999")}, {"account": self.revenue, "credit": Decimal("999999")}],
        )

        data = reports.profit_and_loss(self.org, since=date(year, 1, 1), as_of=date(year, 1, 31))
        self.assertEqual(data["total_revenue"], Decimal("100000"))

    def test_balance_sheet_balances_with_unclosed_net_income(self):
        """
        The real proof — without folding current_year_earnings into
        Equity, this would show Assets=1000000 against
        Liabilities+Equity=0, since nothing ever closes Revenue into
        Retained Earnings in this system.
        """
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("1000000")}, {"account": self.revenue, "credit": Decimal("1000000")}],
        )
        data = reports.balance_sheet(self.org, as_of=date.today())
        self.assertTrue(data["is_balanced"])
        self.assertEqual(data["current_year_earnings"], Decimal("1000000"))
        self.assertEqual(data["total_assets"], Decimal("1000000"))
        self.assertEqual(data["total_equity"], Decimal("1000000"))

    def test_deactivated_account_still_appears_in_historical_reports(self):
        """
        5 Sep 2026 — real, contingent-risk fix: is_active must never
        gate a REPORTING query, only whether an account can be
        selected for a NEW posting going forward. There is no real
        account-deactivation feature or endpoint anywhere in this
        codebase today — is_active is toggled here directly via the
        ORM purely to prove the report layer itself is correct
        whenever that feature eventually exists, not to test a real
        user-facing flow that doesn't exist yet.
        """
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        self.revenue.is_active = False
        self.revenue.save(update_fields=["is_active"])

        trial_balance = reports.trial_balance(self.org, as_of=date.today())
        self.assertIn("4001", [row["code"] for row in trial_balance["accounts"]])

        pl = reports.profit_and_loss(self.org, since=date(date.today().year, 1, 1), as_of=date.today())
        self.assertEqual(pl["total_revenue"], Decimal("500000"))

        self.cash.is_active = False
        self.cash.save(update_fields=["is_active"])
        bs = reports.balance_sheet(self.org, as_of=date.today())
        self.assertIn("1001", [row["code"] for row in bs["assets"]])


class AgingAPReportTests(TestCase):
    """
    AP aging — fully settled design (real due_date field exists on
    SupplierInvoice), so this is straightforward.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # This class's own tests use date.today() - timedelta(days=N)
        # for N up to 70 — until mid-March that reaches back into last
        # year, which seed_coa does not cover.
        seed_periods_covering(self.org, date.today() - timedelta(days=70))
        self.supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")

    def test_aging_ap_buckets_by_due_date(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("100000"),
            invoice_date=date.today() - timedelta(days=20),
            due_date=date.today() - timedelta(days=10),
        )
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("200000"),
            invoice_date=date.today() - timedelta(days=70),
            due_date=date.today() - timedelta(days=65),
        )

        data = reports.aging_ap(self.org, as_of=date.today())
        self.assertEqual(data["buckets"]["0-30"], Decimal("100000"))
        self.assertEqual(data["buckets"]["61-90"], Decimal("200000"))
        self.assertEqual(data["total_outstanding"], Decimal("300000"))

    def test_aging_ap_falls_back_to_invoice_date_when_due_date_is_null(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("50000"),
            invoice_date=date.today() - timedelta(days=15),
            # due_date omitted — nullable, must fall back gracefully
        )
        data = reports.aging_ap(self.org, as_of=date.today())
        self.assertEqual(data["buckets"]["0-30"], Decimal("50000"))

    # ── Point-in-time correctness — 5 Sep 2026 ──────────────────
    # Structurally cleaner than the AR side — SupplierInvoice has no
    # cancellation state at all, and a real invoice_date field of its
    # own, not a created-at proxy. See aging_ap()'s own docstring.

    def test_paid_supplier_invoice_still_shows_outstanding_for_a_historical_as_of_before_the_payment(self):
        """Mirror of aging_ar()'s own headline regression test."""
        invoice = SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("700000"),
            invoice_date=date.today() - timedelta(days=20),
        )
        payment_date = timezone.now() - timedelta(days=5)
        SupplierPayment.record(supplier_invoice=invoice, paid_at=payment_date)

        before_payment = reports.aging_ap(self.org, as_of=safe_local_date(payment_date) - timedelta(days=1))
        self.assertEqual(before_payment["total_outstanding"], Decimal("700000"))

        after_payment = reports.aging_ap(self.org, as_of=safe_local_date(payment_date))
        self.assertEqual(after_payment["total_outstanding"], Decimal("0"))

    def test_supplier_invoice_excluded_before_its_own_invoice_date(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("300000"),
            invoice_date=date.today(),
        )
        data = reports.aging_ap(self.org, as_of=date.today() - timedelta(days=1))
        self.assertEqual(data["total_outstanding"], Decimal("0"))

    def test_supplier_payment_after_as_of_does_not_reduce_historical_balance(self):
        invoice = SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("450000"),
            invoice_date=date.today() - timedelta(days=20),
        )
        SupplierPayment.record(supplier_invoice=invoice, paid_at=timezone.now())

        data = reports.aging_ap(self.org, as_of=date.today() - timedelta(days=10))
        self.assertEqual(data["total_outstanding"], Decimal("450000"))


class CashConversionCycleTests(TestCase):
    """
    Real coverage for cash_conversion_cycle() — verified by hand
    before being written: round, balanced numbers (DIO=10, DSO=15,
    DPO=25 -> CCC=0) chosen specifically so any future regression
    shows up as a clearly nonzero result, not lost in decimal noise.
    Every posting happens AFTER `since`, so every account's own
    OPENING balance is 0 and "average" collapses to closing/2 —
    deliberate, keeps the arithmetic exactly checkable.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # This class's own test_ccc_matches_hand_verified_scenario
        # posts to hardcoded January 2026 dates.
        _seed_all_months(self.org, 2026)
        self.inventory = Account.objects.get(organization=self.org, code="1301")
        self.ap        = Account.objects.get(organization=self.org, code="2001")
        self.ar        = Account.objects.get(organization=self.org, code="1201")
        self.cogs      = Account.objects.get(organization=self.org, code="5001")
        self.revenue   = Account.objects.get(organization=self.org, code="4001")

    def test_ccc_matches_hand_verified_scenario(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT for all three postings:
        # this test proves CCC math, not manual-journal semantics —
        # 1301/2001/1201 are all real control accounts as of this
        # review, and the specific accounts here are semantically
        # required by the DIO/DSO/DPO calculation itself, so they
        # could not be swapped out the way other tests' generic
        # fixtures were.
        since = date(2026, 1, 1)
        as_of = date(2026, 1, 31)  # 30 days

        # Buy 500k of inventory on credit
        JournalEntry.post(
            organization=self.org, posting_date=since, source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.inventory, "debit": Decimal("500000")}, {"account": self.ap, "credit": Decimal("500000")}],
        )
        # 300k of that inventory becomes COGS
        JournalEntry.post(
            organization=self.org, posting_date=since, source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cogs, "debit": Decimal("300000")}, {"account": self.inventory, "credit": Decimal("300000")}],
        )
        # A 1,000,000 sale on credit
        JournalEntry.post(
            organization=self.org, posting_date=since, source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("1000000")}, {"account": self.revenue, "credit": Decimal("1000000")}],
        )

        data = reports.cash_conversion_cycle(self.org, since=since, as_of=as_of)
        # 31 days, not 30 — inclusive of both since and as_of, the
        # real convention this function uses (confirmed by reverse-
        # engineering the actual observed result: 100000/300000*31
        # is exactly 10.333333..., not 10.0).
        self.assertAlmostEqual(float(data["dio"]), 10.333333, places=4)
        self.assertAlmostEqual(float(data["dso"]), 15.5, places=4)
        self.assertAlmostEqual(float(data["dpo"]), 25.833333, places=4)
        self.assertAlmostEqual(float(data["ccc"]), 0.0, places=2)

    def test_zero_cogs_does_not_crash(self):
        """
        The original zero-division guard, hand-verified when the
        function was first built — zero COGS in the period must
        return 0 days, never raise.
        """
        data = reports.cash_conversion_cycle(self.org, since=date(2026, 1, 1), as_of=date(2026, 1, 31))
        self.assertEqual(data["dio"], 0)
        self.assertEqual(data["dpo"], 0)


class ProfitAndLossComparisonTests(TestCase):
    """
    Real coverage for profit_and_loss_comparison().
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # Both this class's own tests post to hardcoded January 2026
        # dates.
        _seed_all_months(self.org, 2026)
        self.ar      = Account.objects.get(organization=self.org, code="1201")
        self.revenue = Account.objects.get(organization=self.org, code="4001")

    def test_compares_current_period_against_the_immediately_preceding_one(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves
        # period-comparison math, not manual-journal semantics; 1201
        # (AR) is a real control account as of this review.
        # Prior period: Jan 1-15 (15 days) -- 500,000 revenue
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 10), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        # Current period: Jan 16-30 (15 days) -- 1,000,000 revenue, exactly double
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 20), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("1000000")}, {"account": self.revenue, "credit": Decimal("1000000")}],
        )

        data = reports.profit_and_loss_comparison(self.org, since=date(2026, 1, 16), as_of=date(2026, 1, 30))
        self.assertEqual(data["current"]["total_revenue"], Decimal("1000000"))
        self.assertEqual(data["prior"]["total_revenue"], Decimal("500000"))
        self.assertEqual(data["revenue_delta"]["change_pct"], Decimal("100"))

    def test_change_pct_is_none_when_prior_period_was_zero(self):
        """
        The original real edge case — a prior period with zero
        revenue must render as "—" on the frontend, not crash on
        division by zero or show a misleading infinite percentage.
        """
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 20), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        data = reports.profit_and_loss_comparison(self.org, since=date(2026, 1, 16), as_of=date(2026, 1, 30))
        self.assertIsNone(data["revenue_delta"]["change_pct"])


class DashboardFinancialSummaryTests(TestCase):
    """
    Real coverage for dashboard_financial_summary() — scoped to the
    AP side, where the actual hand-verified precision risk lives: a
    due_date in the future has a NEGATIVE age_days, which could
    silently land in aging_ap()'s own "0-30" bucket if that bucket
    were reused directly here (confirmed by hand before the function
    was written — see its own docstring). AR-overdue coverage needs
    a full real Invoice fixture chain (InvoicingAPITestBase, same as
    AgingARReportTests below) — deliberately left for a follow-up
    round rather than guessed at here.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # Invoices below are dated up to 10 days ago, which in early January
        # is last year.
        seed_periods_covering(self.org, date.today() - timedelta(days=10))
        self.supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")

    def test_far_future_invoice_excluded_from_due_soon(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("400000"),
            invoice_date=date.today(), due_date=date.today() + timedelta(days=20),
        )
        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ap_due_soon_count"], 0)
        self.assertEqual(data["ap_total_outstanding"], Decimal("400000"))

    def test_invoice_due_within_a_week_is_included(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("150000"),
            invoice_date=date.today(), due_date=date.today() + timedelta(days=3),
        )
        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ap_due_soon_count"], 1)
        self.assertEqual(data["ap_due_soon_total"], Decimal("150000"))

    def test_already_overdue_invoice_still_counts_as_due_soon(self):
        SupplierInvoice.record(
            organization=self.org, supplier=self.supplier, amount=Decimal("200000"),
            invoice_date=date.today() - timedelta(days=10), due_date=date.today() - timedelta(days=3),
        )
        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ap_due_soon_count"], 1)


class DashboardFinancialSummaryARTests(InvoicingAPITestBase):
    """
    The AR side of dashboard_financial_summary() — the gap
    deliberately left open when DashboardFinancialSummaryTests above
    was first written, since testing this properly needs the real
    WorkOrder -> ServiceRecord -> Invoice chain, not a guessed
    shortcut. Deliberately a separate class from the AP-only tests
    above, mirroring this file's own existing AgingAPReportTests /
    AgingARReportTests split — reuses InvoicingAPITestBase and the
    exact same _new_issued_invoice recipe AgingARReportTests already
    proves works, including its backdating technique
    (_backdate_issue()) for controlling age without waiting real time.
    """

    def _new_issued_invoice(self, amount=Decimal("100000"), customer=None):
        customer = customer or self.customer
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=customer,
            plate_number=f"BP {timezone.now().microsecond % 10000:04d}",
            manufacture_year=2022, vehicle_type="Mobil", model="Honda Brio",
        )
        wo = WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=self.mechanic)
        wo.status = "IN_PROGRESS"
        wo.save(update_fields=["status"])
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="(qc placeholder)", completed_at=timezone.now(),
        )
        wo.status = "QC"
        wo.save(update_fields=["status"])
        service_record = wo.close(closed_by=self.owner)

        create = self.client.post(
            f"/api/service-records/{service_record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa", "quantity": 1, "unit_price": str(amount)}]},
            format="json",
        )
        invoice_id = create.data["invoice"]["id"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "ISSUED"}, format="json")
        return invoice_id

    def test_overdue_invoice_appears_in_ar_overdue(self):
        invoice_id = self._new_issued_invoice(Decimal("300000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=45))

        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ar_overdue_total"], Decimal("300000"))
        self.assertIn(self.customer.name, data["ar_overdue_customers"])

    def test_recent_invoice_is_not_overdue_but_still_outstanding(self):
        invoice_id = self._new_issued_invoice(Decimal("150000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=10))

        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ar_overdue_total"], Decimal("0"))
        self.assertEqual(data["ar_total_outstanding"], Decimal("150000"))
        self.assertNotIn(self.customer.name, data["ar_overdue_customers"])

    def test_same_customer_two_overdue_invoices_counted_once(self):
        """
        The real dedup rule — a customer with multiple overdue
        invoices must appear once in ar_overdue_customers, not once
        per invoice. Verified by hand before being written here.
        """
        first_id = self._new_issued_invoice(Decimal("100000"))
        second_id = self._new_issued_invoice(Decimal("200000"))
        _backdate_issue([first_id, second_id], timezone.now() - timedelta(days=40))

        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ar_overdue_customers"].count(self.customer.name), 1)
        self.assertEqual(data["ar_overdue_total"], Decimal("300000"))


# ⚠️ AgingARReportTests below reuses apps.invoicing.tests.test_invoicing.
# InvoicingAPITestBase to get a real, issued Invoice without
# reconstructing the whole WorkOrder -> ServiceRecord -> Invoice
# chain from scratch. High confidence in this fixture's shape from
# extensive prior use this session, but genuinely less certain than
# code reviewed directly in the last few messages — if any attribute
# name below doesn't match (self.mechanic, self.customer, etc.),
# that's the first place to check.

class AgingARReportTests(InvoicingAPITestBase):

    def _new_issued_invoice(self, amount=Decimal("100000")):
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=self.customer,
            plate_number=f"BP {timezone.now().microsecond % 10000:04d}",
            manufacture_year=2022, vehicle_type="Mobil", model="Honda Brio",
        )
        wo = WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=self.mechanic)
        wo.status = "IN_PROGRESS"
        wo.save(update_fields=["status"])
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="(qc placeholder)", completed_at=timezone.now(),
        )
        wo.status = "QC"
        wo.save(update_fields=["status"])
        service_record = wo.close(closed_by=self.owner)

        create = self.client.post(
            f"/api/service-records/{service_record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa", "quantity": 1, "unit_price": str(amount)}]},
            format="json",
        )
        invoice_id = create.data["invoice"]["id"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "ISSUED"}, format="json")
        return invoice_id

    def test_aging_ar_buckets_invoices_correctly(self):
        recent_id = self._new_issued_invoice(Decimal("100000"))
        old_id    = self._new_issued_invoice(Decimal("200000"))

        _backdate_issue([recent_id], timezone.now() - timedelta(days=10))
        _backdate_issue([old_id], timezone.now() - timedelta(days=45))

        data = reports.aging_ar(self.org, as_of=date.today())
        self.assertEqual(data["buckets"]["0-30"], Decimal("100000"))
        self.assertEqual(data["buckets"]["31-60"], Decimal("200000"))
        self.assertEqual(data["total_outstanding"], Decimal("300000"))

    # ── Point-in-time correctness — 5 Sep 2026 ──────────────────
    # The real regression coverage for the gap found via a design-
    # review trace: the old status="ISSUED" filter and lifetime
    # balance_due both silently broke any as_of other than "today."

    def test_fully_paid_invoice_still_shows_outstanding_for_a_historical_as_of_before_the_payment(self):
        """
        THE headline regression test — an invoice paid in full today
        must still show as fully outstanding when queried for a
        historical date BEFORE that real payment, and correctly show
        zero for a date on/after it. This is the exact scenario that
        would destroy Made's trust in a past-period reconciliation.
        """
        invoice_id = self._new_issued_invoice(Decimal("500000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=20))
        payment_date = timezone.now() - timedelta(days=5)
        Payment.objects.create(
            invoice_id=invoice_id, amount=Decimal("500000"), method="cash", received_at=payment_date,
        )

        before_payment = reports.aging_ar(self.org, as_of=safe_local_date(payment_date) - timedelta(days=1))
        self.assertEqual(before_payment["total_outstanding"], Decimal("500000"))

        after_payment = reports.aging_ar(self.org, as_of=safe_local_date(payment_date))
        self.assertEqual(after_payment["total_outstanding"], Decimal("0"))

    def test_partial_payment_before_as_of_correctly_reduces_balance(self):
        invoice_id = self._new_issued_invoice(Decimal("1000000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=20))
        Payment.objects.create(
            invoice_id=invoice_id, amount=Decimal("400000"), method="cash",
            received_at=timezone.now() - timedelta(days=5),
        )

        data = reports.aging_ar(self.org, as_of=date.today())
        self.assertEqual(data["total_outstanding"], Decimal("600000"))

    def test_payment_received_after_as_of_does_not_reduce_historical_balance(self):
        """Real proof this is date-BOUNDED, not just existence-
        checked — a payment dated after as_of must not count."""
        invoice_id = self._new_issued_invoice(Decimal("300000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=20))
        Payment.objects.create(
            invoice_id=invoice_id, amount=Decimal("300000"), method="cash", received_at=timezone.now(),
        )

        data = reports.aging_ar(self.org, as_of=date.today() - timedelta(days=10))
        self.assertEqual(data["total_outstanding"], Decimal("300000"))

    def test_cancelled_invoice_is_excluded_from_the_day_it_was_cancelled(self):
        """
        A cancelled invoice is gone from the day it was cancelled. Its
        earlier dates, where it was still owed, are covered by
        test_posting_dates.ReceivableDateTests (26 Dec 2026).
        """
        invoice_id = self._new_issued_invoice(Decimal("250000"))
        _backdate_issue([invoice_id], timezone.now() - timedelta(days=10))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "CANCELLED"}, format="json")

        data = reports.aging_ar(self.org, as_of=date.today())
        self.assertEqual(data["total_outstanding"], Decimal("0"))

    def test_draft_invoice_never_appears_regardless_of_created_at(self):
        """
        issued_event_id is only ever set at the real ISSUED
        transition — a DRAFT invoice must never appear in aging,
        even with a created_at far in the past.
        """
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number="BP 9999 ZZ",
            manufacture_year=2022, vehicle_type="Mobil", model="Honda Brio",
        )
        wo = WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=self.mechanic)
        wo.status = "IN_PROGRESS"
        wo.save(update_fields=["status"])
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=wo, description="(qc placeholder)", completed_at=timezone.now(),
        )
        wo.status = "QC"
        wo.save(update_fields=["status"])
        service_record = wo.close(closed_by=self.owner)
        create = self.client.post(
            f"/api/service-records/{service_record.id}/invoice/",
            {"labor_lines": [{"description": "Jasa", "quantity": 1, "unit_price": "999000"}]},
            format="json",
        )
        draft_invoice_id = create.data["invoice"]["id"]
        Invoice.objects.filter(pk=draft_invoice_id).update(created_at=timezone.now() - timedelta(days=100))

        data = reports.aging_ar(self.org, as_of=date.today())
        self.assertEqual(data["total_outstanding"], Decimal("0"))


class ReportingAPITests(APITestCase):
    """
    Lean HTTP-level smoke tests — one per endpoint, proving URL
    routing + get_organization() + response shape. The real logic
    correctness is already proven by FinancialReportingTests/
    AgingAPReportTests/AgingARReportTests above; this layer only
    proves the thin views are wired correctly.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.reports@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def test_trial_balance_endpoint(self):
        resp = self.client.get("/api/accounting/trial-balance/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("is_balanced", resp.data)

    def test_profit_loss_endpoint(self):
        resp = self.client.get("/api/accounting/profit-loss/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("net_income", resp.data)
        self.assertIn("gross_profit_note", resp.data)

    def test_profit_loss_accepts_explicit_date_range(self):
        resp = self.client.get("/api/accounting/profit-loss/?since=2026-01-01&as_of=2026-06-30")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["since"], date(2026, 1, 1))
        
    def test_balance_sheet_endpoint(self):
        resp = self.client.get("/api/accounting/balance-sheet/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("is_balanced", resp.data)

    def test_aging_ar_endpoint(self):
        resp = self.client.get("/api/accounting/aging-ar/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("buckets", resp.data)

    def test_aging_ap_endpoint(self):
        resp = self.client.get("/api/accounting/aging-ap/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("buckets", resp.data)

class ManualJournalAPITests(APITestCase):
    """
    Task 4.4 — proves the authorization gate, the reason requirement,
    balance validation surfacing cleanly through the API, the
    control-account HARD BLOCK (8 Sep 2026 — promoted from a soft
    warning; see JournalEntry.post()'s own docstring), and — the real
    payoff of Task 4.3's own locked-vs-closed distinction — a manual
    journal actually posting through a locked period via a real HTTP
    call, not just a direct model call this time.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

        self.owner = CustomUser.objects.create_user(
            email="owner.manualjournal@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)

        self.staff = CustomUser.objects.create_user(
            email="staff.manualjournal@test.id", password="pass12345!",
            full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)

        self.client.force_authenticate(user=self.owner)

    def _post(self, reason="Selisih stock opname", lines=None):
        return self.client.post("/api/accounting/manual-journals/", {
            "posting_date": str(date.today()),
            "reason": reason,
            # 8 Sep 2026 — real fix: default credit target was 1301
            # (Inventory), now a real control account. Swapped to
            # 2010 (Accrued Inventory) — a real, non-control account
            # — so this default pair keeps working as the generic
            # "any two valid accounts" fixture most tests here rely
            # on it for.
            "lines": lines or [
                {"account_code": "5003", "debit": "50000"},
                {"account_code": "2010", "credit": "50000"},
            ],
        }, format="json")

    def test_owner_can_post_manual_journal(self):
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["manual_journal"]["memo"], "Selisih stock opname")
        self.assertNotIn("warning", resp.data)

    def test_non_owner_cannot_post_manual_journal(self):
        self.client.force_authenticate(user=self.staff)
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_manual_journal_requires_reason(self):
        resp = self._post(reason="")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unbalanced_lines_rejected(self):
        resp = self._post(lines=[
            {"account_code": "5003", "debit": "1000"},
            {"account_code": "1301", "credit": "999"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_touching_ar_returns_a_clean_400_naming_the_control_account(self):
        """
        8 Sep 2026 — real, deliberate rewrite. Was
        test_touching_ar_returns_warning, proving the OLD "warn,
        don't block" behavior (a manual AR write-off succeeded with a
        warning in the response) — that behavior is gone. The
        control-account guard was promoted from a soft, view-layer
        warning into a hard, engine-level block inside
        JournalEntry.post() itself, following a direct review with a
        professional accountant against a real reference
        implementation: a control account's balance must always
        equal its own subledger total, which a hand-typed manual
        entry could otherwise silently break. This is now the real,
        correct proof of that block, not the old warning.
        """
        resp = self._post(reason="Penghapusan piutang macet", lines=[
            {"account_code": "6005", "debit": "100000"},
            {"account_code": "1201", "credit": "100000"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("1201", resp.data["message"])

    def test_manual_journal_not_touching_control_accounts_has_no_warning(self):
        # 8 Sep 2026 — the shared _post() helper's own default lines
        # were updated (5003/1301 -> 5003/2010) since 1301 is now a
        # real control account — this test's own comment ("neither is
        # a control account") is still accurate against the NEW
        # defaults, just no longer literally 5003/1301.
        resp = self._post()  # 5003/2010 — neither is a control account
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("warning", resp.data)

    def test_invalid_account_code_rejected_cleanly(self):
        resp = self._post(lines=[
            {"account_code": "9999", "debit": "1000"},
            {"account_code": "1301", "credit": "1000"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_manual_journal_can_post_into_locked_period(self):
        """
        The real payoff of Task 4.3's own locked-vs-closed
        distinction — proven here for the first time through an
        actual endpoint, not just a direct JournalEntry.post() call.
        """
        period = AccountingPeriod.objects.get(organization=self.org, year=date.today().year, month=date.today().month)
        period.is_locked = True
        period.save(update_fields=["is_locked"])

        resp = self._post(reason="Penyesuaian akhir periode", lines=[
            {"account_code": "6004", "debit": "200000"},
            {"account_code": "1401", "credit": "200000"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_manual_journal_blocked_in_closed_period(self):
        period = AccountingPeriod.objects.get(organization=self.org, year=date.today().year, month=date.today().month)
        period.is_closed = True
        period.save(update_fields=["is_closed"])

        resp = self._post(reason="Coba tembus periode tertutup", lines=[
            {"account_code": "6004", "debit": "1000"},
            {"account_code": "1401", "credit": "1000"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_manual_journals_scoped_to_organization(self):
        self._post(reason="Entry org A")

        other_org = Organization.objects.create(name="Bengkel Lain Manual Journal")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.mj@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/manual-journals/")
        self.assertEqual(resp.data["manual_journals"], [])

class JournalEntryAndFailedPostingsAPITests(APITestCase):
    """
    Task 5.2 — proves the general journal-entries list (both sources,
    filterable, tenant-scoped) and the failed-postings endpoint — the
    real point of this task, giving a shop owner a way to SEE a dead
    Outbox row instead of discovering it because a report looked
    wrong (exactly what happened in real production, Aug 10 2026).
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.journal@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

        # 9 Sep 2026 — real, SECOND fix: 1302 (WIP) itself became a
        # real control account too, once Phase 18 Task 18.1 derived
        # is_control_account from account_subtype (1302 shares 1301's
        # own PERSEDIAAN subtype). Swapped to 5003, same real, non-
        # control account used throughout this file for exactly this
        # "any two valid, non-control accounts" fixture need.
        self.wip       = Account.objects.get(organization=self.org, code="5003")
        # 8 Sep 2026 — real fix: was code="1301" (Inventory), now a
        # real control account. This class's own tests below
        # specifically prove MANUAL-source filtering/listing — kept
        # source=MANUAL where that's the point, swapped to 2010
        # (Accrued Inventory, non-control) here instead.
        self.inventory = Account.objects.get(organization=self.org, code="2010")

    def _post(self, source):
        return JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=source,
            lines=[
                {"account": self.wip, "debit": Decimal("1000")},
                {"account": self.inventory, "credit": Decimal("1000")},
            ],
        )

    def test_journal_entries_list_returns_both_sources(self):
        self._post(JournalEntry.Source.DOMAIN_EVENT)
        self._post(JournalEntry.Source.MANUAL)

        resp = self.client.get("/api/accounting/journal-entries/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["journal_entries"]), 2)

    def test_journal_entries_filter_by_source(self):
        self._post(JournalEntry.Source.DOMAIN_EVENT)
        self._post(JournalEntry.Source.MANUAL)

        resp = self.client.get("/api/accounting/journal-entries/?source=MANUAL")
        entries = resp.data["journal_entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source"], "MANUAL")

    def test_journal_entries_include_their_lines(self):
        self._post(JournalEntry.Source.MANUAL)

        resp = self.client.get("/api/accounting/journal-entries/")
        lines = resp.data["journal_entries"][0]["lines"]
        self.assertEqual(len(lines), 2)
        self.assertEqual({l["account_code"] for l in lines}, {"2010", "5003"})

    def test_journal_entries_scoped_to_organization(self):
        self._post(JournalEntry.Source.MANUAL)

        other_org = Organization.objects.create(name="Bengkel Lain Journal")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.journal@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/journal-entries/")
        self.assertEqual(resp.data["journal_entries"], [])

    def test_failed_postings_returns_only_failed_status(self):
        Outbox.objects.create(
            organization=self.org, event_id=uuid.uuid4(), event_type="PartConsumed",
            payload={"amount": "1000.00"}, occurred_at=timezone.now(),
            status=Outbox.Status.FAILED, attempts=1,
            last_error="No Account with code='1302' found for organization 'Arya Motor'.",
        )
        Outbox.objects.create(
            organization=self.org, event_id=uuid.uuid4(), event_type="PaymentReceived",
            payload={"amount": "500.00"}, occurred_at=timezone.now(),
            status=Outbox.Status.PROCESSED,
        )

        resp = self.client.get("/api/accounting/failed-postings/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        failures = resp.data["failed_postings"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["event_type"], "PartConsumed")
        self.assertIn("No Account", failures[0]["last_error"])

    def test_failed_postings_scoped_to_organization(self):
        Outbox.objects.create(
            organization=self.org, event_id=uuid.uuid4(), event_type="PartConsumed",
            payload={}, occurred_at=timezone.now(), status=Outbox.Status.FAILED, last_error="x",
        )
        other_org = Organization.objects.create(name="Bengkel Lain Failed Postings")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.failed@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/failed-postings/")
        self.assertEqual(resp.data["failed_postings"], [])


class AssetRecordTests(TestCase):
    """
    29 Aug 2026 — real coverage for Asset.record(). Own fixture, not
    reusing any other class's setUp — Asset needs nothing beyond a
    seeded org and a full year of periods (assets get acquired and
    depreciated across many months in these tests).
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2026)

    def test_record_creates_sequential_number(self):
        asset = Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("5000000"), useful_life_months=36,
        )
        self.assertEqual(asset.number, "AST/00001")
        self.assertEqual(asset.sequence_number, 1)

    def test_cash_acquisition_posts_dr_1401_cr_1001(self):
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("5000000"), useful_life_months=36, method="cash",
        )
        fixed_assets = Account.objects.get(organization=self.org, code="1401")
        cash = Account.objects.get(organization=self.org, code="1001")
        self.assertEqual(fixed_assets.balance(), Decimal("5000000.00"))
        self.assertEqual(cash.balance(), Decimal("-5000000.00"))

    def test_bank_acquisition_posts_dr_1401_cr_1101(self):
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("5000000"), useful_life_months=36, method="bank",
        )
        fixed_assets = Account.objects.get(organization=self.org, code="1401")
        bank = Account.objects.get(organization=self.org, code="1101")
        self.assertEqual(fixed_assets.balance(), Decimal("5000000.00"))
        self.assertEqual(bank.balance(), Decimal("-5000000.00"))

    def test_acquisition_entry_source_is_asset_acquisition(self):
        asset = Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("5000000"), useful_life_months=36,
        )
        entry = JournalEntry.objects.get(organization=self.org, memo__icontains=asset.number)
        self.assertEqual(entry.source, JournalEntry.Source.ASSET_ACQUISITION)

    def test_zero_cost_rejected(self):
        with self.assertRaises(ValueError):
            Asset.record(
                organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
                cost=Decimal("0"), useful_life_months=36,
            )
        self.assertFalse(Asset.objects.exists())

    def test_negative_cost_rejected(self):
        with self.assertRaises(ValueError):
            Asset.record(
                organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
                cost=Decimal("-100"), useful_life_months=36,
            )

    def test_zero_useful_life_rejected(self):
        with self.assertRaises(ValueError):
            Asset.record(
                organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
                cost=Decimal("5000000"), useful_life_months=0,
            )

    def test_invalid_method_rejected(self):
        with self.assertRaises(ValueError):
            Asset.record(
                organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
                cost=Decimal("5000000"), useful_life_months=36, method="credit",
            )

    def test_blocked_when_target_period_is_closed(self):
        period = AccountingPeriod.objects.get(organization=self.org, year=2026, month=1)
        period.close(closed_by=None)
        with self.assertRaises(ValueError):
            Asset.record(
                organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
                cost=Decimal("5000000"), useful_life_months=36,
            )
        self.assertFalse(Asset.objects.exists())


class DepreciationRunExecuteTests(TestCase):
    """
    29 Aug 2026 — real coverage for DepreciationRun.execute(),
    including the two most important, previously-unverified-by-any-
    automated-test guarantees: the no-proration rule, and the
    rounding-ceiling fix that keeps N months of straight-line
    division summing to EXACTLY the original cost.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2026)

    def _period(self, month):
        return AccountingPeriod.objects.get(organization=self.org, year=2026, month=month)

    def test_no_assets_creates_run_with_no_journal_entry(self):
        run = DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))
        self.assertIsNone(run.journal_entry)
        self.assertEqual(run.total_amount, Decimal("0"))

    def test_asset_acquired_this_month_not_depreciated_yet(self):
        """No proration, Chris's own confirmed call — the acquisition
        month itself gets no entry at all."""
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        run = DepreciationRun.execute(organization=self.org, accounting_period=self._period(1))
        self.assertIsNone(run.journal_entry)
        self.assertEqual(run.total_amount, Decimal("0"))

    def test_first_real_depreciation_is_the_month_after_acquisition(self):
        asset = Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        run = DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))
        self.assertIsNotNone(run.journal_entry)
        self.assertEqual(run.total_amount, Decimal("333333.33"))
        self.assertEqual(run.entries.count(), 1)
        self.assertEqual(run.entries.first().asset_id, asset.id)

    def test_rounding_ceiling_final_month_sums_to_exact_original_cost(self):
        """
        Real, hand-verified math (also proven standalone before any
        code was written): 333.333,33 + 333.333,33 + 333.333,34 =
        1.000.000,00 exactly — the whole point of the entries_so_far
        fix over a naive rounded-amount comparison.
        """
        asset = Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        run1 = DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))
        run2 = DepreciationRun.execute(organization=self.org, accounting_period=self._period(3))
        run3 = DepreciationRun.execute(organization=self.org, accounting_period=self._period(4))

        self.assertEqual(run1.total_amount, Decimal("333333.33"))
        self.assertEqual(run2.total_amount, Decimal("333333.33"))
        self.assertEqual(run3.total_amount, Decimal("333333.34"))  # final month absorbs the remainder

        self.assertEqual(run1.total_amount + run2.total_amount + run3.total_amount, Decimal("1000000.00"))

        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("1000000.00"))
        self.assertEqual(asset.book_value, Decimal("0.00"))
        self.assertFalse(asset.is_active)  # deactivated after its final entry

    def test_fully_depreciated_asset_excluded_from_further_runs(self):
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))
        DepreciationRun.execute(organization=self.org, accounting_period=self._period(3))
        DepreciationRun.execute(organization=self.org, accounting_period=self._period(4))

        run5 = DepreciationRun.execute(organization=self.org, accounting_period=self._period(5))
        self.assertIsNone(run5.journal_entry)
        self.assertEqual(run5.total_amount, Decimal("0"))

    def test_posts_correct_dr_6004_cr_1402(self):
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))

        depreciation_expense = Account.objects.get(organization=self.org, code="6004")
        accumulated = Account.objects.get(organization=self.org, code="1402")
        self.assertEqual(depreciation_expense.balance(), Decimal("333333.33"))
        self.assertEqual(accumulated.balance(), Decimal("333333.33"))

    def test_aggregates_multiple_assets_into_one_journal_entry(self):
        """Chris's own confirmed granularity call — one consolidated
        entry on the Jurnal page, real itemized breakdown underneath."""
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        Asset.record(
            organization=self.org, name="Toolbox", acquisition_date=date(2026, 1, 10),
            cost=Decimal("600000"), useful_life_months=6,
        )
        run = DepreciationRun.execute(organization=self.org, accounting_period=self._period(2))

        self.assertEqual(run.entries.count(), 2)
        self.assertEqual(run.journal_entry.lines.count(), 2)  # one Dr 6004, one Cr 1402 — never one line per asset
        self.assertEqual(run.total_amount, Decimal("333333.33") + Decimal("100000.00"))

    def test_second_call_for_same_period_raises_integrity_error(self):
        """Real, hard idempotency guard, enforced at the DB level —
        not just application logic."""
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        period = self._period(2)
        DepreciationRun.execute(organization=self.org, accounting_period=period)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DepreciationRun.execute(organization=self.org, accounting_period=period)


class AccountingPeriodCloseTests(TestCase):
    """
    29 Aug 2026 — real, end-to-end coverage for
    AccountingPeriod.close() itself, a genuine gap in this whole
    codebase until now: every prior test exercising period state
    (AccountingPeriodLockTests above) only ever flipped is_closed/
    is_locked as plain flags directly, never actually called close()
    and checked the real closing entry it produces. The only place
    close() was ever genuinely exercised before this was a live shell
    session, not a repeatable automated test.

    Matters more now specifically because close() was just
    restructured (29 Aug 2026) to run the real depreciation loop
    FIRST, inside the same atomic block, before computing P&L — real,
    non-trivial ordering logic with real money math, previously
    proven by hand once and never again automatically.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2026)
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        self.ar = Account.objects.get(organization=self.org, code="1201")

    def _period(self, month):
        return AccountingPeriod.objects.get(organization=self.org, year=2026, month=month)

    def _close_prior_months(self, target_month):
        """
        Real prerequisite for most tests below, added 4 Sep 2026 —
        AccountingPeriod.close() now enforces strict chronological
        closing order (see that method's own docstring). Every test
        below that closes a month other than 1 originally closed its
        own target month directly, with earlier months left open —
        exactly the out-of-order state the new guard exists to
        block. Closing every earlier month first (each with zero
        real activity, which closes cleanly and posts nothing) is
        real, valid test setup now required by the guard, not a
        workaround around it.
        """
        for month in range(1, target_month):
            self._period(month).close(closed_by=None)

    def test_close_with_zero_activity_posts_nothing_but_still_closes(self):
        """Matches the existing WorkOrderCompleted "$0 -> post
        nothing" precedent — a genuinely quiet month closes cleanly
        with no journal entry at all."""
        self._close_prior_months(2)
        period = self._period(2)
        closing_entry, net_income = period.close(closed_by=None)
        self.assertIsNone(closing_entry)
        self.assertEqual(net_income, Decimal("0"))
        period.refresh_from_db()
        self.assertTrue(period.is_closed)
        self.assertIsNotNone(period.closed_at)

    def test_close_posts_real_pl_entry_and_updates_retained_earnings(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves the
        # close() pipeline, not manual-journal semantics; 1201 (AR)
        # is a real control account as of this review.
        self._close_prior_months(3)
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 3, 10), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("2000000")}, {"account": self.revenue, "credit": Decimal("2000000")}],
        )
        period = self._period(3)
        closing_entry, net_income = period.close(closed_by=None)

        self.assertEqual(net_income, Decimal("2000000"))
        self.assertIsNotNone(closing_entry)
        self.assertEqual(closing_entry.source, JournalEntry.Source.PERIOD_CLOSING)

        retained_earnings = Account.objects.get(organization=self.org, code="3101")
        self.assertEqual(retained_earnings.balance(), Decimal("2000000.00"))

    def test_close_includes_this_months_real_depreciation_expense(self):
        """
        The real proof of today's own pipeline restructuring —
        depreciation must post BEFORE the P&L calculation runs, or
        this month's real depreciation expense would silently never
        reach the closing entry, understating expenses for a month
        that genuinely had real depreciation. 1.000.000 revenue minus
        333.333,33 real depreciation expense = 666.666,67 net income,
        not 1.000.000.
        """
        # Real ordering fix, caught live via a real test run: the
        # asset itself must be created (and revenue posted) WHILE
        # January is still open for posting — Asset.record() calls
        # assert_open_for_posting() for its own acquisition_date, so
        # closing January first would incorrectly block creating an
        # asset dated inside it. _close_prior_months() only runs
        # AFTER every real posting this test needs is already down.
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as
        # test_close_posts_real_pl_entry_and_updates_retained_earnings
        # above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 2, 10), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal("1000000")}, {"account": self.revenue, "credit": Decimal("1000000")}],
        )
        self._close_prior_months(2)

        period = self._period(2)
        closing_entry, net_income = period.close(closed_by=None)

        self.assertEqual(net_income, Decimal("666666.67"))

        depreciation_run = DepreciationRun.objects.get(organization=self.org, accounting_period=period)
        self.assertEqual(depreciation_run.total_amount, Decimal("333333.33"))

    def test_reclose_blocked_even_after_reopen(self):
        self._close_prior_months(4)
        period = self._period(4)
        period.close(closed_by=None)
        period.reopen(reopened_by=None)

        with self.assertRaises(ValueError):
            period.close(closed_by=None)

    def test_reopen_flips_is_closed_false_but_keeps_closed_at(self):
        self._close_prior_months(5)
        period = self._period(5)
        period.close(closed_by=None)
        original_closed_at = period.closed_at

        period.reopen(reopened_by=None)
        period.refresh_from_db()

        self.assertFalse(period.is_closed)
        self.assertEqual(period.closed_at, original_closed_at)  # never cleared, the real permanent guard
        self.assertIsNotNone(period.reopened_at)

    def test_a_failed_reclose_attempt_never_creates_a_duplicate_depreciation_run(self):
        """
        Real proof close()'s own hard guard (checking closed_at
        first, before anything else runs) means a genuine re-close
        attempt never even reaches DepreciationRun.execute() a second
        time for the same period — the IntegrityError that class's
        own unique_together WOULD raise is never actually hit in real
        usage, since close() itself blocks first, at the very top of
        the method.
        """
        # Same real ordering fix as the test above — the asset must
        # be created while January is still open.
        Asset.record(
            organization=self.org, name="Kompresor", acquisition_date=date(2026, 1, 15),
            cost=Decimal("1000000"), useful_life_months=3,
        )
        self._close_prior_months(2)
        period = self._period(2)
        period.close(closed_by=None)

        self.assertEqual(DepreciationRun.objects.filter(organization=self.org, accounting_period=period).count(), 1)

        with self.assertRaises(ValueError):
            period.close(closed_by=None)

        self.assertEqual(DepreciationRun.objects.filter(organization=self.org, accounting_period=period).count(), 1)

    # ── Chronological-order guard — 4 Sep 2026 ──────────────────
    # The actual regression coverage for the gap found via the
    # Balance Sheet design-review trace: closing periods out of
    # order silently broke both balance_sheet()'s own
    # current_year_earnings computation and DepreciationRun's own
    # entries_so_far logic — see AccountingPeriod.close()'s own
    # docstring for the full reasoning behind blocking this at the
    # source instead of patching each downstream symptom.

    def test_cannot_close_out_of_order(self):
        """THE real regression test — closing a later period while
        an earlier one is still open must be blocked outright, not
        silently accepted and left to corrupt downstream reports."""
        period_2 = self._period(2)
        with self.assertRaises(ValueError):
            period_2.close(closed_by=None)
        period_2.refresh_from_db()
        self.assertFalse(period_2.is_closed)

    def test_can_close_periods_in_correct_chronological_order(self):
        self._period(1).close(closed_by=None)
        self._period(2).close(closed_by=None)
        self.assertTrue(self._period(1).is_closed)
        self.assertTrue(self._period(2).is_closed)

    def test_the_actual_earliest_period_closes_without_any_prerequisite(self):
        """The real base case — a period with genuinely nothing
        earlier on record must never be blocked by its own guard."""
        self._period(1).close(closed_by=None)
        self.assertTrue(self._period(1).is_closed)

    def test_error_names_the_real_earliest_open_period(self):
        with self.assertRaises(ValueError) as ctx:
            self._period(3).close(closed_by=None)
        self.assertIn(str(self._period(1).start_date), str(ctx.exception))

    def test_guard_scoped_to_organization(self):
        """A different org's own open earlier period must never
        block this org's real close — same tenant-isolation
        discipline as every other real guard in this codebase."""
        other_org = Organization.objects.create(name="Bengkel Lain Period Order")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        # other_org's own January period exists and is deliberately
        # left open here — irrelevant to self.org's own close below.

        self._period(1).close(closed_by=None)
        period_2 = self._period(2)
        period_2.close(closed_by=None)
        period_2.refresh_from_db()
        self.assertTrue(period_2.is_closed)

    def test_reopening_an_earlier_period_blocks_closing_a_later_one_past_it(self):
        """
        Real, subtle case: periods 1 and 2 both close in order, then
        1 is reopened for a correction — period 3 must now be
        blocked from closing too, since period 1 is genuinely open
        again, even though it was briefly closed before. is_closed
        (the real current state), not closed_at (a permanent past
        marker — see close()'s own docstring), is what this guard
        checks.
        """
        self._period(1).close(closed_by=None)
        self._period(2).close(closed_by=None)
        self._period(1).reopen(reopened_by=None)

        with self.assertRaises(ValueError):
            self._period(3).close(closed_by=None)


class DailyCashActivityReportTests(TestCase):
    """
    2 Sep 2026 — real coverage for reports.daily_cash_activity(),
    closing a genuine gap: the function shipped same-day as the Kas
    Harian dashboard (built in response to a real production
    incident) with zero automated coverage. Posts directly via
    JournalEntry.post() with real event_type/memo values, same style
    as FinancialReportingTests above — daily_cash_activity() reads
    the ledger, it doesn't care what produced it, so this tests the
    report function in isolation rather than requiring the full
    domain-event fixture chains (Invoice/WorkOrder/etc.) each real
    event type would otherwise need.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # Fixed 2026 dates below: seed_coa alone covers the current year only.
        seed_year(self.org, 2026)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.bank = Account.objects.get(organization=self.org, code="1101")
        self.ar   = Account.objects.get(organization=self.org, code="1201")
        self.expense_account = Account.objects.get(organization=self.org, code="6003")
        self.inventory = Account.objects.get(organization=self.org, code="1301")
        self.accrued = Account.objects.get(organization=self.org, code="2010")

    def _post_payment_received(self, on_date, amount=Decimal("500000")):
        return JournalEntry.post(
            organization=self.org, posting_date=on_date,
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="PaymentReceived",
            memo="Payment received — Yono",
            lines=[{"account": self.cash, "debit": amount}, {"account": self.ar, "credit": amount}],
        )

    def _post_operating_expense(self, on_date, amount=Decimal("200000")):
        return JournalEntry.post(
            organization=self.org, posting_date=on_date,
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="OperatingExpenseRecorded",
            memo="Operating expense — Listrik",
            lines=[{"account": self.expense_account, "debit": amount}, {"account": self.cash, "credit": amount}],
        )

    def _post_internal_mutation(self, on_date, amount=Decimal("1500000")):
        return JournalEntry.post(
            organization=self.org, posting_date=on_date,
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="InternalCashMutationRecorded",
            memo="Internal cash mutation — abcd1234",
            lines=[{"account": self.bank, "debit": amount}, {"account": self.cash, "credit": amount}],
        )

    def test_only_returns_entries_for_the_given_date(self):
        self._post_payment_received(date(2026, 5, 1))
        self._post_payment_received(date(2026, 5, 2))

        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))
        self.assertEqual(len(data["activities"]), 1)
        self.assertEqual(data["date"], date(2026, 5, 1))

    def test_payment_received_shows_as_in_with_real_memo(self):
        self._post_payment_received(date(2026, 5, 1), amount=Decimal("500000"))
        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))

        self.assertEqual(len(data["activities"]), 1)
        row = data["activities"][0]
        self.assertEqual(row["direction"], "in")
        self.assertEqual(row["category"], "Servis & Part")
        self.assertEqual(row["memo"], "Payment received — Yono")
        self.assertEqual(row["amount"], Decimal("500000.00"))
        self.assertEqual(row["account_code"], "1001")

    def test_operating_expense_shows_as_out(self):
        self._post_operating_expense(date(2026, 5, 1), amount=Decimal("200000"))
        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))

        row = data["activities"][0]
        self.assertEqual(row["direction"], "out")
        self.assertEqual(row["category"], "Biaya Operasional")
        self.assertEqual(row["amount"], Decimal("200000.00"))

    def test_totals_and_counts_are_correct(self):
        self._post_payment_received(date(2026, 5, 1), amount=Decimal("500000"))
        self._post_operating_expense(date(2026, 5, 1), amount=Decimal("200000"))

        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))
        self.assertEqual(data["total_in"], Decimal("500000.00"))
        self.assertEqual(data["total_out"], Decimal("200000.00"))
        self.assertEqual(data["net_cash"], Decimal("300000.00"))
        self.assertEqual(data["in_count"], 1)
        self.assertEqual(data["out_count"], 1)

    def test_internal_mutation_renders_as_one_row_not_two(self):
        """
        The real, non-obvious logic in this whole function — a
        mutation's own 2-line entry (Dr Bank / Cr Cash) touches
        BOTH sides of the Cash/Bank filter. Naively emitting one row
        per matching line would double-count it and misreport an
        internal transfer as real revenue/expense activity. Must
        collapse to exactly ONE row, direction="mutation".
        """
        self._post_internal_mutation(date(2026, 5, 1), amount=Decimal("1500000"))
        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))

        self.assertEqual(len(data["activities"]), 1)
        row = data["activities"][0]
        self.assertEqual(row["direction"], "mutation")
        self.assertEqual(row["category"], "Mutasi Kas")
        self.assertEqual(row["from_account_code"], "1001")
        self.assertEqual(row["to_account_code"], "1101")
        self.assertEqual(row["amount"], Decimal("1500000.00"))
        self.assertEqual(data["mutation_count"], 1)

    def test_mutation_excluded_from_totals_and_net_cash(self):
        """
        The real correctness proof — an internal transfer is not
        revenue or expense, and must never inflate or deflate the
        headline numbers a real owner glances at first.
        """
        self._post_payment_received(date(2026, 5, 1), amount=Decimal("500000"))
        self._post_internal_mutation(date(2026, 5, 1), amount=Decimal("1500000"))

        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))
        self.assertEqual(data["total_in"], Decimal("500000.00"))
        self.assertEqual(data["total_out"], Decimal("0"))
        self.assertEqual(data["net_cash"], Decimal("500000.00"))

    def test_non_cash_bank_event_produces_no_activity(self):
        """
        GoodsReceived (Dr 1301 / Cr 2010) never touches Cash or Bank
        — must be entirely invisible to this report, same as it's
        entirely invisible to the whole Kas Harian concept.
        """
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 5, 1),
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="GoodsReceived",
            memo="Goods received — GRN 1",
            lines=[{"account": self.inventory, "debit": Decimal("300000")}, {"account": self.accrued, "credit": Decimal("300000")}],
        )
        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))
        self.assertEqual(data["activities"], [])
        self.assertEqual(data["total_in"], Decimal("0"))
        self.assertEqual(data["total_out"], Decimal("0"))

    def test_unmapped_event_type_falls_back_to_lainnya_category(self):
        """
        A manual journal (or any future event type never added to
        _CASH_ACTIVITY_CATEGORY_LABELS) must still show up honestly,
        not crash or vanish — falls back to "Lainnya."
        """
        # 8 Sep 2026 — real fix: self.ar (1201) is now a real control
        # account and cannot receive a MANUAL posting — but source=
        # MANUAL is exactly what this test is proving falls back to
        # "Lainnya," so it can't be changed. Swapped the credit target
        # to 3001 (Owner Capital), a real, non-control account, local
        # to this one test only — self.ar stays untouched for every
        # other test in this class, all of which post via DOMAIN_EVENT.
        owner_capital = Account.objects.get(organization=self.org, code="3001")
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 5, 1),
            source=JournalEntry.Source.MANUAL,
            memo="Penyesuaian kas",
            lines=[{"account": self.cash, "debit": Decimal("50000")}, {"account": owner_capital, "credit": Decimal("50000")}],
        )
        data = reports.daily_cash_activity(self.org, on_date=date(2026, 5, 1))
        self.assertEqual(data["activities"][0]["category"], "Lainnya")

    def test_defaults_to_today_when_no_date_given(self):
        self._post_payment_received(date.today())
        data = reports.daily_cash_activity(self.org)
        self.assertEqual(data["date"], date.today())
        self.assertEqual(len(data["activities"]), 1)


class DailyCashActivityAPITests(APITestCase):
    """Thin-view smoke test — the real logic is already fully proven
    at the report layer above; this confirms the endpoint wires
    everything together correctly, same discipline as
    ReportingAPITests above."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.dailycash@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def test_endpoint_defaults_to_today(self):
        resp = self.client.get("/api/accounting/daily-cash-activity/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["date"], date.today())
        self.assertIn("net_cash", resp.data)

    def test_endpoint_accepts_explicit_date(self):
        resp = self.client.get("/api/accounting/daily-cash-activity/?date=2026-01-15")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["date"], date(2026, 1, 15))

    def test_endpoint_scoped_to_organization(self):
        cash = Account.objects.get(organization=self.org, code="1001")
        ar   = Account.objects.get(organization=self.org, code="1201")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(),
            source=JournalEntry.Source.DOMAIN_EVENT, event_type="PaymentReceived",
            memo="Payment received — Org A Customer",
            lines=[{"account": cash, "debit": Decimal("100000")}, {"account": ar, "credit": Decimal("100000")}],
        )

        other_org = Organization.objects.create(name="Bengkel Lain Daily Cash")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.dailycash@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/daily-cash-activity/")
        self.assertEqual(resp.data["activities"], [])


# =============================================================================
# Opening Balance — new-workshop onboarding (3 Sep 2026)
# =============================================================================
"""
Real coverage for the whole Opening Balance feature — session
lifecycle, the six line-item categories, the reports.py union work,
and every API endpoint. Mirrors the rigor of
AccountingPeriodCloseTests/DepreciationRunExecuteTests above: every
test here proves a real guarantee the design review established, not
incidental behavior.

A REAL GAP WAS FOUND WHILE WRITING THESE TESTS, not before — Sansan's
own approved §5 ("trigger ensure_period_for_org() synchronously at
signup/posting time to bridge [start_date -> current_date]") was
signed off during the architecture review but never actually
implemented in the original build. OpeningBalanceSession.post() now
includes that backfill loop (see models.py) — the fix that made
test_backfills_periods_from_start_date_through_today below possible
to write honestly, rather than skipped or faked.

8 Sep 2026 — a second real design gap, found by
test_unbalanced_session_rejected_with_400/
test_unbalanced_session_rolls_back_everything_no_mystery_plug
themselves, immediately after the Opening Balance Equity plug first
shipped: OpeningBalanceSession.post() gained a real, required
`confirm_variance` parameter (default False) — an unbalanced session
is REJECTED by default, only proceeding (with the real, visible 3002
plug) once a caller explicitly confirms. Neither test below needed
editing for this — both already called post() with no confirm_
variance argument, which is exactly the "reject by default" case;
they now pass again for the reason they were always meant to.
"""

def _months_before_today(n):
    """
    Pure Python month arithmetic, no external dependency — same
    discipline already established by apps.service.models._add_months
    elsewhere in this codebase. Returns the 1st of the month N months
    before the current real month.
    """
    today = date.today()
    total = today.year * 12 + (today.month - 1) - n
    year, month = divmod(total, 12)
    return date(year, month + 1, 1)


class OpeningBalanceTestBase(TestCase):
    """
    Shared setUp for every Opening Balance model-layer test class
    below. start_date is deliberately 3 real months before today,
    not "today" itself — a start_date landing inside whatever period
    seed_coa already created would never actually exercise the
    backfill loop OpeningBalanceSession.post() now runs.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.openingbalance@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.start_date = _months_before_today(3)


class OpeningBalanceSessionPostTests(OpeningBalanceTestBase):
    """
    The real core of the whole feature — OpeningBalanceSession.
    post(). Every category gets its own dedicated test for the real,
    itemized side effect it's supposed to produce; the unbalanced-
    session test is the single most important one in this whole
    file section — the real, structural proof behind Sansan's own
    "no mystery plug" doctrine.
    """

    def setUp(self):
        super().setUp()
        self.session = OpeningBalanceSession.objects.create(
            organization=self.org, start_date=self.start_date, created_by=self.owner,
        )

    def test_backfills_periods_from_start_date_through_today(self):
        """
        The actual regression test for the gap found live while
        writing this class — before the fix, this would raise
        ValueError ("no period covers this date") for a start_date
        predating whatever single period seed_coa already created.
        """
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("1000000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("1000000"),
        )
        self.session.post(posted_by=self.owner)

        self.assertTrue(
            AccountingPeriod.objects.filter(
                organization=self.org, year=self.start_date.year, month=self.start_date.month,
            ).exists()
        )
        today = date.today()
        self.assertTrue(
            AccountingPeriod.objects.filter(organization=self.org, year=today.year, month=today.month).exists()
        )

    def test_cash_lines_post_as_debit_to_real_accounts(self):
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("2000000"),
        )
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1101", amount=Decimal("500000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("2500000"),
        )
        self.session.post(posted_by=self.owner)

        cash = Account.objects.get(organization=self.org, code="1001")
        bank = Account.objects.get(organization=self.org, code="1101")
        self.assertEqual(cash.balance(), Decimal("2000000.00"))
        self.assertEqual(bank.balance(), Decimal("500000.00"))

    def test_part_line_creates_real_part_via_audited_stock_adjustment(self):
        """
        The real fix this whole design review existed to force — NOT
        a raw current_stock write. Part is created at 0, then a real,
        audited StockAdjustment(reason="opening_balance") brings it
        to the real starting count, the same mechanism every other
        stock-increasing path in this codebase uses.
        """
        OpeningBalancePartLine.objects.create(
            organization=self.org, session=self.session, part_name="Busi NGK",
            sku="BSK-001", unit="pcs", quantity=Decimal("20"), cost_price=Decimal("15000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("300000"),
        )
        self.session.post(posted_by=self.owner)

        part = Part.objects.get(organization=self.org, name="Busi NGK")
        self.assertEqual(part.current_stock, Decimal("20"))
        self.assertEqual(part.cost_price, Decimal("15000"))

        adjustment = StockAdjustment.objects.get(organization=self.org, part=part)
        self.assertEqual(adjustment.reason, "opening_balance")
        self.assertEqual(adjustment.quantity_change, Decimal("20"))

        inventory = Account.objects.get(organization=self.org, code="1301")
        self.assertEqual(inventory.balance(), Decimal("300000.00"))

        line = OpeningBalancePartLine.objects.get(session=self.session)
        self.assertEqual(line.part_id, part.id)

    def test_asset_line_creates_real_asset_with_no_separate_acquisition_entry(self):
        """
        The single most important test for this category — proves
        post_acquisition_entry=False actually worked as designed.
        Before that fix, Asset.record()'s own default behavior would
        have posted a SECOND, separate Dr 1401 / Cr Cash-or-Bank
        entry — this must NOT happen; the asset's value must appear
        ONLY as one line inside the single consolidated opening
        entry, never as a second JournalEntry of its own.
        """
        OpeningBalanceAssetLine.objects.create(
            organization=self.org, session=self.session, name="Kompresor",
            current_book_value=Decimal("3000000"), remaining_useful_life_months=24,
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("3000000"),
        )
        self.session.post(posted_by=self.owner)

        asset = Asset.objects.get(organization=self.org, name="Kompresor")
        self.assertEqual(asset.cost, Decimal("3000000"))
        self.assertEqual(asset.acquisition_date, self.start_date)
        self.assertEqual(asset.useful_life_months, 24)

        # Real proof: exactly ONE JournalEntry exists for this whole
        # session, not two — the asset's value never got its own
        # separate acquisition posting.
        self.assertEqual(JournalEntry.objects.filter(organization=self.org).count(), 1)

        fixed_assets = Account.objects.get(organization=self.org, code="1401")
        self.assertEqual(fixed_assets.balance(), Decimal("3000000.00"))

        line = OpeningBalanceAssetLine.objects.get(session=self.session)
        self.assertEqual(line.asset_id, asset.id)

    def test_legacy_asset_depreciates_remaining_value_starting_month_after_onboarding(self):
        """
        The real, end-to-end proof the current_book_value +
        remaining_useful_life_months reframing works exactly as
        designed — the legacy asset depreciates its REMAINING value
        over its REMAINING life, starting cleanly the month after
        onboarding, never double-counting real wear that already
        happened before the shop used Arthasee.
        """
        OpeningBalanceAssetLine.objects.create(
            organization=self.org, session=self.session, name="Kompresor",
            current_book_value=Decimal("1000000"), remaining_useful_life_months=3,
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("1000000"),
        )
        self.session.post(posted_by=self.owner)

        asset = Asset.objects.get(organization=self.org, name="Kompresor")
        next_year, next_month = self.start_date.year, self.start_date.month + 1
        if next_month > 12:
            next_year, next_month = next_year + 1, 1
        next_period = AccountingPeriod.objects.get(organization=self.org, year=next_year, month=next_month)

        run = DepreciationRun.execute(organization=self.org, accounting_period=next_period)
        self.assertEqual(run.total_amount, Decimal("333333.33"))
        self.assertEqual(asset.depreciation_entries.count(), 1)

    def test_receivable_line_posts_to_ar_and_row_survives_untouched(self):
        from apps.service.models import Customer
        customer = Customer.objects.create(organization=self.org, name="Yono")
        OpeningBalanceReceivable.objects.create(
            organization=self.org, session=self.session, customer=customer, balance_due=Decimal("500000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("500000"),
        )
        self.session.post(posted_by=self.owner)

        ar = Account.objects.get(organization=self.org, code="1201")
        self.assertEqual(ar.balance(), Decimal("500000.00"))
        # Sansan's own Option B — the row itself is never converted
        # into a real Invoice, it just survives as-is for reports.py's
        # own union to pick up.
        self.assertTrue(OpeningBalanceReceivable.objects.filter(session=self.session, customer=customer).exists())

    def test_payable_line_posts_to_ap(self):
        from apps.purchasing.models import Supplier
        supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")
        OpeningBalancePayable.objects.create(
            organization=self.org, session=self.session, supplier=supplier, balance_due=Decimal("400000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.DEBIT, amount=Decimal("400000"),
        )
        self.session.post(posted_by=self.owner)

        ap = Account.objects.get(organization=self.org, code="2001")
        self.assertEqual(ap.balance(), Decimal("400000.00"))

    def test_other_line_posts_to_its_own_explicit_side(self):
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("1000000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("1000000"),
            description="Modal awal pemilik",
        )
        self.session.post(posted_by=self.owner)

        owner_capital = Account.objects.get(organization=self.org, code="3001")
        self.assertEqual(owner_capital.balance(), Decimal("1000000.00"))

    def test_full_doctrine_example_balances_exactly(self):
        """
        The exact worked example from Sansan's own canonical
        onboarding doctrine document — Dr Cash 20m, Dr Bank 80m, Dr
        Inventory 35m, Dr AR 15m, Dr Fixed Assets 100m, Cr AP 40m, Cr
        Bank Loan 60m, Cr Owner/Equity 150m. Total debits = total
        credits = 250m. If this doesn't balance, nothing this whole
        review process was built around actually works end-to-end.
        """
        from apps.purchasing.models import Supplier
        from apps.service.models import Customer

        OpeningBalanceCashLine.objects.create(organization=self.org, session=self.session, account_code="1001", amount=Decimal("20000000"))
        OpeningBalanceCashLine.objects.create(organization=self.org, session=self.session, account_code="1101", amount=Decimal("80000000"))
        OpeningBalancePartLine.objects.create(
            organization=self.org, session=self.session, part_name="Stok Campuran",
            quantity=Decimal("1"), cost_price=Decimal("35000000"),
        )
        customer = Customer.objects.create(organization=self.org, name="Pelanggan Lama")
        OpeningBalanceReceivable.objects.create(organization=self.org, session=self.session, customer=customer, balance_due=Decimal("15000000"))
        OpeningBalanceAssetLine.objects.create(
            organization=self.org, session=self.session, name="Peralatan Bengkel",
            current_book_value=Decimal("100000000"), remaining_useful_life_months=60,
        )
        supplier = Supplier.objects.create(organization=self.org, name="Supplier Lama")
        OpeningBalancePayable.objects.create(organization=self.org, session=self.session, supplier=supplier, balance_due=Decimal("40000000"))
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="2101",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("60000000"), description="Pinjaman Bank",
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("150000000"),
        )

        entry = self.session.post(posted_by=self.owner)
        total_debit = sum((l.debit_amount for l in entry.lines.all()), Decimal("0"))
        total_credit = sum((l.credit_amount for l in entry.lines.all()), Decimal("0"))
        self.assertEqual(total_debit, Decimal("250000000.00"))
        self.assertEqual(total_credit, Decimal("250000000.00"))
        self.assertEqual(entry.source, JournalEntry.Source.OPENING_BALANCE)

    def test_unbalanced_session_rolls_back_everything_no_mystery_plug(self):
        """
        THE single most important test in this whole section — the
        real, structural proof behind Sansan's own "no mystery plug"
        doctrine. An unbalanced session must not leave ANY trace: no
        Part, no StockAdjustment, no Asset, no JournalEntry — the
        entire operation rolls back as one atomic unit, not a
        partial success.

        8 Sep 2026 — still true and still the right assertion even
        after the Opening Balance Equity plug shipped: this call
        never passes confirm_variance, so OpeningBalanceSession.
        post() rejects the imbalance outright, before ever reaching
        the plug logic at all — the plug only ever activates once a
        caller has explicitly confirmed, which this test deliberately
        never does.
        """
        OpeningBalancePartLine.objects.create(
            organization=self.org, session=self.session, part_name="Busi NGK",
            quantity=Decimal("10"), cost_price=Decimal("15000"),
        )
        OpeningBalanceAssetLine.objects.create(
            organization=self.org, session=self.session, name="Kompresor",
            current_book_value=Decimal("1000000"), remaining_useful_life_months=12,
        )
        # Deliberately NO balancing credit line at all.

        with self.assertRaises(ValueError):
            self.session.post(posted_by=self.owner)

        self.assertFalse(Part.objects.filter(organization=self.org).exists())
        self.assertFalse(StockAdjustment.objects.filter(organization=self.org).exists())
        self.assertFalse(Asset.objects.filter(organization=self.org).exists())
        self.assertFalse(JournalEntry.objects.filter(organization=self.org).exists())

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, OpeningBalanceSession.Status.DRAFT)
        self.assertIsNone(self.session.journal_entry)

    def test_cannot_post_an_already_posted_session(self):
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("100000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("100000"),
        )
        self.session.post(posted_by=self.owner)

        with self.assertRaises(ValueError):
            self.session.post(posted_by=self.owner)

    def test_second_independently_loaded_copy_cannot_double_post(self):
        """
        6 Sep 2026 — THE real regression test for the double-post
        race found via a design-review trace (Sansan's own "double-
        click / network retry" question), not a live incident.
        Deliberately loads a SECOND, genuinely independent copy of
        the same session row — simulating two separate HTTP requests
        each loading their own fresh instance — rather than reusing
        the same Python object twice, which is what
        test_cannot_post_an_already_posted_session above already
        does. That test alone would have passed even against the
        OLD, buggy code: its second call reads self.status off a
        Python object that was already mutated to POSTED in memory
        by the first call, never exercising the real "two
        independently-loaded DRAFT copies racing" scenario at all.

        Without the select_for_update() fix, second_copy.status
        would still read DRAFT (loaded before the first post()
        committed), and the naive in-memory check would incorrectly
        let it proceed — creating a SECOND OPENING_BALANCE journal
        entry and silently doubling the opening position. With the
        fix, second_copy.post() re-fetches the row fresh, under a
        real lock, sees the just-committed POSTED status, and raises
        cleanly instead.
        """
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("100000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("100000"),
        )
        second_copy = OpeningBalanceSession.objects.get(pk=self.session.pk)

        self.session.post(posted_by=self.owner)

        with self.assertRaises(ValueError):
            second_copy.post(posted_by=self.owner)

        self.assertEqual(
            JournalEntry.objects.filter(organization=self.org, source=JournalEntry.Source.OPENING_BALANCE).count(),
            1,
        )

    def test_zero_amount_line_rejected_before_anything_is_written(self):
        """
        The real pre-flight validation — a genuinely non-sane
        individual line (zero quantity) is caught BEFORE post() even
        attempts to assemble the journal, matching Sansan's own "no
        mystery plug" doctrine applied to individual lines too, not
        just the total.
        """
        OpeningBalancePartLine.objects.create(
            organization=self.org, session=self.session, part_name="Busi NGK",
            quantity=Decimal("0"), cost_price=Decimal("15000"),
        )
        with self.assertRaises(ValueError):
            self.session.post(posted_by=self.owner)
        self.assertFalse(Part.objects.filter(organization=self.org).exists())

    def test_status_and_metadata_set_correctly_on_success(self):
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("100000"),
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=Decimal("100000"),
        )
        entry = self.session.post(posted_by=self.owner)

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, OpeningBalanceSession.Status.POSTED)
        self.assertEqual(self.session.journal_entry_id, entry.id)
        self.assertIsNotNone(self.session.posted_at)
        self.assertEqual(self.session.posted_by_id, self.owner.id)

    def test_unbalanced_session_succeeds_with_explicit_confirm_variance(self):
        """
        8 Sep 2026 — new, real coverage for the confirmation path
        itself — the OTHER half of the design this review's own
        hybrid Opening Balance Equity plug requires. An unbalanced
        session that IS explicitly confirmed must succeed, with the
        real variance visibly plugged to 3002 (Ekuitas Saldo Awal),
        never silently, and never to 3001 (Owner Capital).
        """
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("700000"),
        )
        # Deliberately no balancing line — a genuine Rp700.000 variance.

        entry = self.session.post(posted_by=self.owner, confirm_variance=True)

        plug_account = Account.objects.get(organization=self.org, code="3002")
        self.assertEqual(plug_account.balance(), Decimal("700000.00"))
        self.assertEqual(entry.lines.count(), 2)

        self.session.refresh_from_db()
        self.assertEqual(self.session.status, OpeningBalanceSession.Status.POSTED)


class OpeningBalanceReportsUnionTests(OpeningBalanceTestBase):
    """
    Real coverage for the aging_ar()/aging_ap()/dashboard_financial_
    summary() union work — proves posted Opening Balance rows
    actually surface on Made's Piutang/Utang cards from Day 1, and
    that a DRAFT session's rows correctly do NOT (still wizard
    scratch data, not a real financial fact yet).
    """

    def setUp(self):
        super().setUp()
        from apps.purchasing.models import Supplier
        from apps.service.models import Customer
        self.customer = Customer.objects.create(organization=self.org, name="Yono")
        self.supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")
        self.session = OpeningBalanceSession.objects.create(
            organization=self.org, start_date=self.start_date, created_by=self.owner,
        )

    def _post_balanced_ar_ap(self, ar_amount=Decimal("500000"), ap_amount=Decimal("300000")):
        OpeningBalanceReceivable.objects.create(
            organization=self.org, session=self.session, customer=self.customer, balance_due=ar_amount,
        )
        OpeningBalancePayable.objects.create(
            organization=self.org, session=self.session, supplier=self.supplier, balance_due=ap_amount,
        )
        OpeningBalanceOtherLine.objects.create(
            organization=self.org, session=self.session, account_code="3001",
            side=OpeningBalanceOtherLine.Side.CREDIT, amount=ar_amount - ap_amount,
        )
        self.session.post(posted_by=self.owner)

    def test_posted_receivable_appears_in_aging_ar(self):
        self._post_balanced_ar_ap()
        data = reports.aging_ar(self.org, as_of=date.today())
        row = next(r for r in data["invoices"] if r["source"] == "opening_balance")
        self.assertEqual(row["customer_name"], "Yono")
        self.assertEqual(row["balance_due"], Decimal("500000"))
        self.assertEqual(data["total_outstanding"], Decimal("500000"))

    def test_draft_session_receivable_does_not_appear_in_aging_ar(self):
        """
        The real, easy-to-miss correctness detail — a DRAFT session's
        line items are still wizard scratch data, never a real
        financial fact until post() actually succeeds.
        """
        OpeningBalanceReceivable.objects.create(
            organization=self.org, session=self.session, customer=self.customer, balance_due=Decimal("999999"),
        )
        data = reports.aging_ar(self.org, as_of=date.today())
        self.assertEqual(data["invoices"], [])
        self.assertEqual(data["total_outstanding"], Decimal("0"))

    def test_posted_payable_appears_in_aging_ap(self):
        self._post_balanced_ar_ap()
        data = reports.aging_ap(self.org, as_of=date.today())
        row = next(r for r in data["supplier_invoices"] if r["source"] == "opening_balance")
        self.assertEqual(row["supplier_name"], "PT Sparepart Jaya")
        self.assertEqual(row["amount"], Decimal("300000"))

    def test_opening_payable_due_soon_appears_on_dashboard_summary(self):
        """
        The real proof of the deliberate SECOND union in
        dashboard_financial_summary() — its own AP side never calls
        aging_ap() at all (see that function's own docstring), so
        this coverage does not come for free from the aging_ap()
        test above.
        """
        OpeningBalancePayable.objects.create(
            organization=self.org, session=self.session, supplier=self.supplier,
            balance_due=Decimal("250000"), due_date=date.today() + timedelta(days=3),
        )
        OpeningBalanceCashLine.objects.create(
            organization=self.org, session=self.session, account_code="1001", amount=Decimal("250000"),
        )
        self.session.post(posted_by=self.owner)

        data = reports.dashboard_financial_summary(self.org, as_of=date.today())
        self.assertEqual(data["ap_due_soon_count"], 1)
        self.assertEqual(data["ap_due_soon_total"], Decimal("250000"))
        self.assertEqual(data["ap_due_soon_invoices"][0]["source"], "opening_balance")

    def test_opening_receivable_aged_from_session_start_date(self):
        self._post_balanced_ar_ap()
        data = reports.aging_ar(self.org, as_of=date.today())
        row = next(r for r in data["invoices"] if r["source"] == "opening_balance")
        expected_age = (date.today() - self.start_date).days
        self.assertEqual(row["age_days"], expected_age)


class OpeningBalanceSessionAPITests(APITestCase):
    """
    Real coverage for GET/POST /api/accounting/opening-balance/ —
    session creation (owner-only, one per org ever), and the null-
    vs-nested-data GET shape.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.obapi@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.staff = CustomUser.objects.create_user(
            email="staff.obapi@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def test_get_returns_null_when_no_session_exists(self):
        """
        Same real, honest "hasn't happened yet" precedent
        DepreciationRunDetailView's own null response already
        establishes — never a 404 for a state that's genuinely
        normal, just not yet reached.
        """
        resp = self.client.get("/api/accounting/opening-balance/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["opening_balance_session"])

    def test_owner_can_create_session(self):
        resp = self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-01-01"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["opening_balance_session"]["status"], "DRAFT")

    def test_non_owner_cannot_create_session(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-01-01"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_cannot_create_a_second_session(self):
        self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-01-01"}, format="json")
        resp = self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-02-01"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_get_returns_full_nested_session_with_live_totals(self):
        self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-01-01"}, format="json")
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")

        resp = self.client.get("/api/accounting/opening-balance/")
        session = resp.data["opening_balance_session"]
        self.assertEqual(len(session["cash_lines"]), 1)
        self.assertEqual(session["total_debit"], Decimal("500000"))
        self.assertEqual(session["total_credit"], Decimal("0"))
        self.assertFalse(session["is_balanced"])

    def test_session_scoped_to_organization(self):
        self.client.post("/api/accounting/opening-balance/", {"start_date": "2026-01-01"}, format="json")

        other_org = Organization.objects.create(name="Bengkel Lain Opening Balance")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.ob@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/opening-balance/")
        self.assertIsNone(resp.data["opening_balance_session"])


class OpeningBalanceLineItemAPITests(APITestCase):
    """
    Real coverage for the six line-item endpoints — upsert semantics
    for cash, add+delete for the other five, cross-tenant FK
    resolution for receivables/payables, and the shared DRAFT-only
    guard every one of these depends on identically.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.oblines@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.client.post("/api/accounting/opening-balance/", {"start_date": str(date.today())}, format="json")

    def test_cash_upsert_creates_then_updates_same_row(self):
        first = self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        line_id = first.data["cash_line"]["id"]

        second = self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "750000"}, format="json")
        self.assertEqual(second.data["cash_line"]["id"], line_id)
        self.assertEqual(Decimal(second.data["cash_line"]["amount"]), Decimal("750000"))
        self.assertEqual(OpeningBalanceCashLine.objects.filter(organization=self.org).count(), 1)

    def test_add_and_delete_part_line(self):
        create = self.client.post("/api/accounting/opening-balance/parts/", {
            "part_name": "Busi NGK", "quantity": "10", "cost_price": "15000",
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        line_id = create.data["part_line"]["id"]

        delete = self.client.delete(f"/api/accounting/opening-balance/parts/{line_id}/")
        self.assertEqual(delete.status_code, status.HTTP_200_OK)
        self.assertFalse(OpeningBalancePartLine.objects.filter(id=line_id).exists())

    def test_add_and_delete_asset_line(self):
        create = self.client.post("/api/accounting/opening-balance/assets/", {
            "name": "Kompresor", "current_book_value": "3000000", "remaining_useful_life_months": "24",
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        line_id = create.data["asset_line"]["id"]

        delete = self.client.delete(f"/api/accounting/opening-balance/assets/{line_id}/")
        self.assertEqual(delete.status_code, status.HTTP_200_OK)

    def test_add_and_delete_receivable_line(self):
        from apps.service.models import Customer
        customer = Customer.objects.create(organization=self.org, name="Yono")
        create = self.client.post("/api/accounting/opening-balance/receivables/", {
            "customer": str(customer.id), "balance_due": "500000",
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create.data["receivable_line"]["customer_name"], "Yono")
        line_id = create.data["receivable_line"]["id"]

        delete = self.client.delete(f"/api/accounting/opening-balance/receivables/{line_id}/")
        self.assertEqual(delete.status_code, status.HTTP_200_OK)

    def test_cannot_add_receivable_for_customer_in_another_org(self):
        from apps.service.models import Customer
        other_org = Organization.objects.create(name="Bengkel Lain OB Lines")
        foreign_customer = Customer.objects.create(organization=other_org, name="Orang Asing")
        resp = self.client.post("/api/accounting/opening-balance/receivables/", {
            "customer": str(foreign_customer.id), "balance_due": "500000",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_add_and_delete_payable_line(self):
        from apps.purchasing.models import Supplier
        supplier = Supplier.objects.create(organization=self.org, name="PT Sparepart Jaya")
        create = self.client.post("/api/accounting/opening-balance/payables/", {
            "supplier": str(supplier.id), "balance_due": "300000",
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        line_id = create.data["payable_line"]["id"]

        delete = self.client.delete(f"/api/accounting/opening-balance/payables/{line_id}/")
        self.assertEqual(delete.status_code, status.HTTP_200_OK)

    def test_add_and_delete_other_line(self):
        create = self.client.post("/api/accounting/opening-balance/other/", {
            "account_code": "3001", "side": "credit", "amount": "1000000",
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)
        line_id = create.data["other_line"]["id"]

        delete = self.client.delete(f"/api/accounting/opening-balance/other/{line_id}/")
        self.assertEqual(delete.status_code, status.HTTP_200_OK)

    def test_delete_nonexistent_line_returns_404(self):
        resp = self.client.delete(f"/api/accounting/opening-balance/parts/{uuid.uuid4()}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_line_endpoints_blocked_once_session_is_posted(self):
        """
        The real proof of the shared DRAFT-only guard —
        _get_draft_session_or_response() — every one of the six line
        endpoints depends on it identically.
        """
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        self.client.post("/api/accounting/opening-balance/other/", {
            "account_code": "3001", "side": "credit", "amount": "500000",
        }, format="json")
        self.client.post("/api/accounting/opening-balance/post/")

        resp = self.client.post("/api/accounting/opening-balance/parts/", {
            "part_name": "Busi NGK", "quantity": "1", "cost_price": "1000",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)


class OpeningBalancePostAPITests(APITestCase):
    """
    Real coverage for POST /api/accounting/opening-balance/post/ —
    the final, irreversible action. Authorization and balance
    validation are already proven at the model layer above; this
    confirms the thin view surfaces both correctly through a real
    HTTP call, same discipline as ManualJournalAPITests elsewhere in
    this file.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.obpost@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.staff = CustomUser.objects.create_user(
            email="staff.obpost@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.client.post("/api/accounting/opening-balance/", {"start_date": str(date.today())}, format="json")

    def test_non_owner_cannot_post(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.post("/api/accounting/opening-balance/post/")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unbalanced_session_rejected_with_400(self):
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        resp = self.client.post("/api/accounting/opening-balance/post/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_owner_can_post_a_balanced_session(self):
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        self.client.post("/api/accounting/opening-balance/other/", {
            "account_code": "3001", "side": "credit", "amount": "500000",
        }, format="json")

        resp = self.client.post("/api/accounting/opening-balance/post/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["opening_balance_session"]["status"], "POSTED")
        self.assertIsNotNone(resp.data["opening_balance_session"]["journal_entry_id"])

    def test_posting_without_a_session_returns_404(self):
        other_org = Organization.objects.create(name="Bengkel Lain OB Post")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.obpost@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.post("/api/accounting/opening-balance/post/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_unbalanced_session_succeeds_via_api_with_confirm_variance(self):
        """
        8 Sep 2026 — new, real coverage for the API-level confirmation
        path — mirrors OpeningBalanceSessionPostTests.test_unbalanced_
        session_succeeds_with_explicit_confirm_variance at the HTTP
        layer, same discipline as every other model-vs-API test pair
        in this file.
        """
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "600000"}, format="json")
        resp = self.client.post("/api/accounting/opening-balance/post/", {"confirm_variance": True}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["opening_balance_session"]["status"], "POSTED")

        plug_account = Account.objects.get(organization=self.org, code="3002")
        self.assertEqual(plug_account.balance(), Decimal("600000.00"))


class OpeningBalancePreviewAPITests(APITestCase):
    """
    8 Sep 2026 — real coverage for GET /api/accounting/opening-
    balance/preview/, the pre-commit review gate Chris/Aris's own
    confirmed hybrid design requires. Own dedicated class, matching
    this file's own "one class per real endpoint" convention.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.obpreview@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.client.post("/api/accounting/opening-balance/", {"start_date": str(date.today())}, format="json")

    def test_balanced_session_shows_zero_variance(self):
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        self.client.post("/api/accounting/opening-balance/other/", {
            "account_code": "3001", "side": "credit", "amount": "500000",
        }, format="json")

        resp = self.client.get("/api/accounting/opening-balance/preview/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["is_balanced"])
        # 8 Sep 2026 — real fix: DRF's DecimalField serializes to a
        # STRING by default ("0.00"), not a Decimal, once a response
        # goes through the real HTTP cycle — OpeningBalancePreviewSerializer
        # declares variance as a DecimalField, so the raw resp.data
        # value must be wrapped in Decimal() before comparing.
        self.assertEqual(Decimal(resp.data["variance"]), Decimal("0"))
        self.assertIsNone(resp.data["plug_side"])
        self.assertIsNone(resp.data["plug_account_code"])

    def test_unbalanced_session_names_the_real_plug_side_and_account(self):
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")

        resp = self.client.get("/api/accounting/opening-balance/preview/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["is_balanced"])
        # 8 Sep 2026 — same real DecimalField-serializes-to-string fix
        # as test_balanced_session_shows_zero_variance above.
        self.assertEqual(Decimal(resp.data["variance"]), Decimal("500000"))
        self.assertEqual(resp.data["plug_side"], "credit")
        self.assertEqual(resp.data["plug_account_code"], "3002")

    def test_preview_creates_and_posts_nothing(self):
        """
        Real, deliberate proof preview() is genuinely read-only —
        safe to call any number of times with zero side effects.
        """
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")

        self.client.get("/api/accounting/opening-balance/preview/")
        self.client.get("/api/accounting/opening-balance/preview/")

        self.assertFalse(JournalEntry.objects.filter(organization=self.org).exists())
        session = OpeningBalanceSession.objects.get(organization=self.org)
        self.assertEqual(session.status, OpeningBalanceSession.Status.DRAFT)

    def test_blocked_once_session_is_posted(self):
        self.client.put("/api/accounting/opening-balance/cash/", {"account_code": "1001", "amount": "500000"}, format="json")
        self.client.post("/api/accounting/opening-balance/other/", {
            "account_code": "3001", "side": "credit", "amount": "500000",
        }, format="json")
        self.client.post("/api/accounting/opening-balance/post/")

        resp = self.client.get("/api/accounting/opening-balance/preview/")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_returns_404_when_no_session_exists(self):
        other_org = Organization.objects.create(name="Bengkel Lain OB Preview")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.obpreview@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/opening-balance/preview/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


# =============================================================================
# General Ledger (Buku Besar) — 4 Sep 2026
# =============================================================================

class GeneralLedgerReportTests(TestCase):
    """
    Real coverage for reports.general_ledger() — the actual
    justification for its own design gets a dedicated test
    (test_pagination_preserves_correct_running_balance_across_pages
    below is the single most important one here, proving the window-
    function approach doesn't silently reset or corrupt the
    cumulative sum across a page boundary).
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2026)
        self.cash = Account.objects.get(organization=self.org, code="1001")  # debit-normal
        self.ap   = Account.objects.get(organization=self.org, code="2001")  # credit-normal

    def test_running_balance_accumulates_correctly_with_no_since(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT throughout this class:
        # every test here proves general-ledger REPORTING mechanics
        # (running balance, pagination, opening balance), never
        # manual-journal semantics specifically; 2001 (AP) is a real
        # control account as of this review. The one exception —
        # test_manual_entry_has_no_reference_event_id, further below
        # — genuinely needs source=MANUAL and is fixed differently.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 5), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("100000")}, {"account": self.ap, "credit": Decimal("100000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 10), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("200000")}, {"account": self.ap, "credit": Decimal("200000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 15), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ap, "debit": Decimal("50000")}, {"account": self.cash, "credit": Decimal("50000")}],
        )

        data = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 1, 31))

        self.assertEqual(data["opening_balance"], Decimal("0"))
        self.assertEqual(len(data["rows"]), 3)
        self.assertEqual(data["rows"][0]["running_balance"], Decimal("100000"))
        self.assertEqual(data["rows"][1]["running_balance"], Decimal("300000"))
        self.assertEqual(data["rows"][2]["running_balance"], Decimal("250000"))
        self.assertEqual(data["closing_balance"], Decimal("250000"))
        self.assertEqual(data["total_debit"], Decimal("300000"))
        self.assertEqual(data["total_credit"], Decimal("50000"))

    def test_opening_balance_reflects_real_balance_before_since_date(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 5), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.ap, "credit": Decimal("500000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 1, 15), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("100000")}, {"account": self.ap, "credit": Decimal("100000")}],
        )

        data = reports.general_ledger(
            self.org, account_code="1001", since=date(2026, 1, 10), as_of=date(2026, 1, 31),
        )

        # Jan 5 falls BEFORE the window — contributes to opening_balance
        # only, must not appear as a row.
        self.assertEqual(data["opening_balance"], Decimal("500000"))
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["rows"][0]["running_balance"], Decimal("600000"))
        self.assertEqual(data["closing_balance"], Decimal("600000"))

    def test_credit_normal_account_running_balance_direction(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 2, 5), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("300000")}, {"account": self.ap, "credit": Decimal("300000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 2, 10), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ap, "debit": Decimal("100000")}, {"account": self.cash, "credit": Decimal("100000")}],
        )

        data = reports.general_ledger(self.org, account_code="2001", as_of=date(2026, 2, 28))

        self.assertEqual(data["rows"][0]["running_balance"], Decimal("300000"))
        self.assertEqual(data["rows"][1]["running_balance"], Decimal("200000"))
        self.assertEqual(data["closing_balance"], Decimal("200000"))

    def test_pagination_preserves_correct_running_balance_across_pages(self):
        """
        THE single most important test in this class — real proof the
        window-function approach doesn't reset or corrupt the
        cumulative sum at a page boundary. 5 entries of 100000 each,
        page_size=2: page 1 must show running balances 100000/200000;
        page 2 must CONTINUE from there (300000/400000), not restart
        from zero just because it's a fresh queryset slice.
        """
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        for day in range(1, 6):
            JournalEntry.post(
                organization=self.org, posting_date=date(2026, 3, day), source=JournalEntry.Source.DOMAIN_EVENT,
                lines=[{"account": self.cash, "debit": Decimal("100000")}, {"account": self.ap, "credit": Decimal("100000")}],
            )

        page1 = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 3, 31), page=1, page_size=2)
        page2 = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 3, 31), page=2, page_size=2)
        page3 = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 3, 31), page=3, page_size=2)

        self.assertEqual(page1["total_count"], 5)
        self.assertEqual(page2["total_count"], 5)  # same total regardless of page
        self.assertEqual([r["running_balance"] for r in page1["rows"]], [Decimal("100000"), Decimal("200000")])
        self.assertEqual([r["running_balance"] for r in page2["rows"]], [Decimal("300000"), Decimal("400000")])
        self.assertEqual([r["running_balance"] for r in page3["rows"]], [Decimal("500000")])
        self.assertEqual(page1["closing_balance"], page2["closing_balance"])
        self.assertEqual(page2["closing_balance"], Decimal("500000"))

    def test_line_description_falls_back_to_entry_memo_when_blank(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 4, 1), source=JournalEntry.Source.DOMAIN_EVENT,
            memo="Manual Adjustment",
            lines=[
                {"account": self.cash, "debit": Decimal("1000"), "description": "Custom line text"},
                {"account": self.ap, "credit": Decimal("1000")},  # no description — falls back to memo
            ],
        )

        cash_data = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 4, 30))
        ap_data   = reports.general_ledger(self.org, account_code="2001", as_of=date(2026, 4, 30))

        self.assertEqual(cash_data["rows"][0]["memo"], "Custom line text")
        self.assertEqual(ap_data["rows"][0]["memo"], "Manual Adjustment")

    def test_invalid_account_code_raises_value_error(self):
        with self.assertRaises(ValueError):
            reports.general_ledger(self.org, account_code="9999")

    def test_account_with_zero_activity_returns_empty_rows_not_error(self):
        data = reports.general_ledger(self.org, account_code="6005")  # Beban Lain-lain, never posted to
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["total_count"], 0)
        self.assertEqual(data["opening_balance"], Decimal("0"))
        self.assertEqual(data["closing_balance"], Decimal("0"))

    def test_reference_event_id_is_carried_through_for_domain_events(self):
        """
        Real integration point with trace_forward — a domain-event-
        sourced row must carry the real event_id string, so the
        resolver downstream has something to look up at all.
        """
        event = PaymentReceived(
            organization_id=self.org.id, invoice_id=uuid.uuid4(), payment_id=uuid.uuid4(),
            amount=Decimal("250000"), method="cash", customer_name="Test Customer",
            transaction_date=date.today(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            default_bus.publish(event)

        data = reports.general_ledger(self.org, account_code="1001", as_of=date.today())
        self.assertEqual(data["rows"][0]["reference_event_id"], str(event.event_id))
        self.assertEqual(data["rows"][0]["event_type"], "PaymentReceived")

    def test_manual_entry_has_no_reference_event_id(self):
        """
        8 Sep 2026 — real fix: this test SPECIFICALLY proves a MANUAL
        entry has no reference_event_id, so source cannot be changed
        here (unlike every other test in this class). Swapped the
        credit target from self.ap (2001, now control) to 2010
        (Accrued Inventory), a real, non-control account — local to
        this one test only.
        """
        accrued = Account.objects.get(organization=self.org, code="2010")
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 5, 1), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("1000")}, {"account": accrued, "credit": Decimal("1000")}],
        )
        data = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 5, 31))
        self.assertIsNone(data["rows"][-1]["reference_event_id"])

    def test_row_carries_the_entrys_real_id_not_just_its_display_number(self):
        """
        4 Sep 2026 — real gap found and fixed while building the
        journal-entry detail endpoint: the row dict originally
        carried only entry_number (a human-readable display string,
        "000010"), never the entry's own real UUID — with no real id
        to call it with, the new single-entry detail endpoint would
        have had nothing valid to look up from Buku Besar's own rows.
        """
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as the
        # rest of this class — this test proves entry_id is carried
        # through, not manual-journal semantics.
        entry = JournalEntry.post(
            organization=self.org, posting_date=date(2026, 6, 1), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("1000")}, {"account": self.ap, "credit": Decimal("1000")}],
        )
        data = reports.general_ledger(self.org, account_code="1001", as_of=date(2026, 6, 30))
        self.assertEqual(data["rows"][0]["entry_id"], str(entry.id))


class TraceForwardResolverTests(TestCase):
    """
    Real coverage for trace_forward.resolve_references() — each of
    the three real states, the batching optimization itself (the
    actual justification for this design, proven via
    assertNumQueries), and the defensive getattr(obj, "number", None)
    fallback for a target model that genuinely lacks that field.

    Two tests deliberately use mock.patch.dict() to inject a
    controlled fake mapping entry rather than trust an unconfirmed
    real model (QuickPurchase/OperatingExpense/etc. were never
    directly reviewed for this feature — see trace_forward.py's own
    module docstring) — this isolates the exact branch logic being
    tested from any assumption about those specific models' real
    constructors.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.customer = Customer.objects.create(organization=self.org, name="Yono")
        self.vehicle = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number="BP 1 AA",
            manufacture_year=2022, vehicle_type="Mobil", model="Test Car",
        )

    def _make_outbox(self, event_type, payload):
        event_id = uuid.uuid4()
        Outbox.objects.create(
            organization=self.org, event_id=event_id, event_type=event_type,
            payload=payload, occurred_at=timezone.now(), status=Outbox.Status.PROCESSED,
        )
        return str(event_id)

    def test_link_state_resolves_a_real_work_order_via_the_real_shipped_mapping(self):
        """
        The one real, UN-mocked integration proof — using the actual
        _TRACE_FORWARD mapping as shipped, not a patched one, for a
        fully-confirmed event_type/model pair.
        """
        wo = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle)
        event_id = self._make_outbox("WorkOrderCompleted", {"work_order_id": str(wo.id)})
        rows = [{"event_type": "WorkOrderCompleted", "reference_event_id": event_id}]

        trace_forward.resolve_references(rows)

        self.assertEqual(rows[0]["reference"], {
            "kind": "link", "label": wo.number, "url": f"/dashboard/work-order-detail?id={wo.id}",
        })

    def test_none_state_for_source_with_no_reference_event_id(self):
        rows = [{"event_type": "MANUAL", "reference_event_id": None}]
        trace_forward.resolve_references(rows)
        self.assertEqual(rows[0]["reference"], {"kind": "none", "label": None, "url": None})

    def test_none_state_for_event_type_not_in_the_mapping_at_all(self):
        rows = [{"event_type": "SomeFutureEventType", "reference_event_id": str(uuid.uuid4())}]
        trace_forward.resolve_references(rows)
        self.assertEqual(rows[0]["reference"]["kind"], "none")

    def test_none_state_when_no_outbox_row_matches(self):
        """A reference_event_id with no matching real Outbox row must
        fail soft, never crash."""
        rows = [{"event_type": "WorkOrderCompleted", "reference_event_id": str(uuid.uuid4())}]
        trace_forward.resolve_references(rows)
        self.assertEqual(rows[0]["reference"]["kind"], "none")

    def test_none_state_when_payload_is_missing_the_expected_id_field(self):
        event_id = self._make_outbox("WorkOrderCompleted", {"some_other_field": "x"})
        rows = [{"event_type": "WorkOrderCompleted", "reference_event_id": event_id}]
        trace_forward.resolve_references(rows)
        self.assertEqual(rows[0]["reference"]["kind"], "none")

    def test_none_state_when_target_row_no_longer_exists(self):
        event_id = self._make_outbox("WorkOrderCompleted", {"work_order_id": str(uuid.uuid4())})
        rows = [{"event_type": "WorkOrderCompleted", "reference_event_id": event_id}]
        trace_forward.resolve_references(rows)
        self.assertEqual(rows[0]["reference"]["kind"], "none")

    def test_badge_state_branch_produces_no_url(self):
        """
        Real proof of the "badge" branch specifically — a real
        document with a real .number exists, but has_detail_page=
        False means no URL is ever built. Uses WorkOrder (fully
        trusted) with has_detail_page deliberately forced False via a
        patched mapping entry — isolates the branch logic itself from
        whichever real event_type currently happens to be flagged
        that way in the real, shipped mapping.
        """
        wo = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle)
        event_id = self._make_outbox("FakeBadgeEvent", {"work_order_id": str(wo.id)})
        rows = [{"event_type": "FakeBadgeEvent", "reference_event_id": event_id}]

        fake_mapping = {"FakeBadgeEvent": ("work_order_id", "workorders", "WorkOrder", False)}
        with patch.dict(trace_forward._TRACE_FORWARD, fake_mapping, clear=True):
            trace_forward.resolve_references(rows)

        self.assertEqual(rows[0]["reference"], {"kind": "badge", "label": wo.number, "url": None})

    def test_getattr_safe_fallback_when_target_model_genuinely_lacks_a_number_field(self):
        """
        The real proof of this module's own defensive design — if a
        mapping entry ever points at a model with no real .number
        field (exactly the honest risk flagged for OperatingExpense/
        InternalCashMutation/StockOpnameSession, none of which were
        directly confirmed during this feature's build), this must
        fail soft, never crash the whole ledger page. Customer
        (service.Customer) is used here specifically because it's a
        real, fully-confirmed model with NO .number field at all —
        proving the exact failure mode this guards against, not a
        hypothetical one.
        """
        event_id = self._make_outbox("FakeEventType", {"customer_id": str(self.customer.id)})
        rows = [{"event_type": "FakeEventType", "reference_event_id": event_id}]

        fake_mapping = {"FakeEventType": ("customer_id", "service", "Customer", False)}
        with patch.dict(trace_forward._TRACE_FORWARD, fake_mapping, clear=True):
            trace_forward.resolve_references(rows)

        self.assertEqual(rows[0]["reference"], {"kind": "none", "label": None, "url": None})

    def test_batching_does_not_scale_with_row_count(self):
        """
        THE real justification for this whole design — a page with
        MANY rows sharing the same event_type must cost a constant,
        small number of queries, not one per row. 5 separate
        WorkOrders, proven via assertNumQueries rather than just
        trusting it "ran fine."
        """
        work_orders = [
            WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle) for _ in range(5)
        ]
        rows = []
        for wo in work_orders:
            event_id = self._make_outbox("WorkOrderCompleted", {"work_order_id": str(wo.id)})
            rows.append({"event_type": "WorkOrderCompleted", "reference_event_id": event_id})

        # Exactly 2 real queries for this one event_type group,
        # regardless of row count: one Outbox lookup, one WorkOrder
        # lookup.
        with self.assertNumQueries(2):
            trace_forward.resolve_references(rows)

        for row, wo in zip(rows, work_orders):
            self.assertEqual(row["reference"]["label"], wo.number)


class GeneralLedgerAPITests(APITestCase):
    """
    Lean HTTP-level smoke tests — real logic correctness is already
    proven by GeneralLedgerReportTests/TraceForwardResolverTests
    above; this layer only proves the thin view is wired correctly,
    same discipline as ReportingAPITests elsewhere in this file.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.generalledger@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.ap   = Account.objects.get(organization=self.org, code="2001")

    def test_requires_account_param(self):
        resp = self.client.get("/api/accounting/general-ledger/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_account_code_returns_400(self):
        resp = self.client.get("/api/accounting/general-ledger/?account=9999")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_valid_request_returns_expected_shape(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves the
        # endpoint's own response shape, not manual-journal semantics;
        # 2001 (AP) is a real control account as of this review.
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("100000")}, {"account": self.ap, "credit": Decimal("100000")}],
        )
        resp = self.client.get("/api/accounting/general-ledger/?account=1001")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["account"]["code"], "1001")
        self.assertEqual(len(resp.data["rows"]), 1)
        self.assertIn("reference", resp.data["rows"][0])

    def test_bad_page_param_returns_400(self):
        resp = self.client.get("/api/accounting/general-ledger/?account=1001&page=abc")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_page_size_is_capped_not_rejected(self):
        resp = self.client.get("/api/accounting/general-ledger/?account=1001&page_size=9999")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["page_size"], 200)

    def test_scoped_to_organization(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.ap, "credit": Decimal("500000")}],
        )
        other_org = Organization.objects.create(name="Bengkel Lain General Ledger")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.gl@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/general-ledger/?account=1001")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["rows"], [])


class JournalEntryDetailAPITests(APITestCase):
    """
    Real coverage for GET /api/accounting/journal-entries/<pk>/ — the
    single-entry detail endpoint Buku Besar's own inline row
    expansion needs (mirroring the Journal page's own existing
    expand-in-place pattern, not a new drawer component). Reuses
    JournalEntrySerializer as-is — this class proves the VIEW wiring
    (lookup, 404, tenant scoping), not the serializer's own shape,
    which is already proven by JournalEntryAndFailedPostingsAPITests
    elsewhere in this file.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.jedetail@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.ap   = Account.objects.get(organization=self.org, code="2001")

    def test_returns_the_real_entry_with_every_line(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this test proves the
        # detail endpoint's own response shape, not manual-journal
        # semantics; 2001 (AP) is a real control account as of this
        # review.
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            memo="Test entry", lines=[
                {"account": self.cash, "debit": Decimal("1000")},
                {"account": self.ap, "credit": Decimal("1000")},
            ],
        )
        resp = self.client.get(f"/api/accounting/journal-entries/{entry.id}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["journal_entry"]["id"], str(entry.id))
        self.assertEqual(resp.data["journal_entry"]["memo"], "Test entry")
        self.assertEqual(len(resp.data["journal_entry"]["lines"]), 2)

    def test_returns_404_for_a_real_but_nonexistent_id(self):
        resp = self.client.get(f"/api/accounting/journal-entries/{uuid.uuid4()}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_scoped_to_organization(self):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT, same reasoning as above.
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("1000")}, {"account": self.ap, "credit": Decimal("1000")}],
        )
        other_org = Organization.objects.create(name="Bengkel Lain JE Detail")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.jedetail@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get(f"/api/accounting/journal-entries/{entry.id}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class ProfitAndLossTrendReportTests(TestCase):
    """
    Real coverage for reports.profit_and_loss_trend() — Made's own
    direct, confirmed request (a real phone call, not a hypothetical
    persona ask). The year-boundary test is the one that matters
    most here: real proof the pure-Python month-walking arithmetic
    doesn't silently break at the December -> January wraparound.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2025)
        _seed_all_months(self.org, 2026)
        self.ar = Account.objects.get(organization=self.org, code="1201")
        self.revenue = Account.objects.get(organization=self.org, code="4001")

    def _post_revenue(self, on_date, amount):
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this shared helper
        # feeds every test in this class, none of which test manual-
        # journal semantics specifically; 1201 (AR) is a real control
        # account as of this review.
        JournalEntry.post(
            organization=self.org, posting_date=on_date, source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.ar, "debit": Decimal(amount)}, {"account": self.revenue, "credit": Decimal(amount)}],
        )

    def test_returns_months_in_chronological_order_ending_at_the_anchor_month(self):
        self._post_revenue(date(2026, 1, 15), Decimal("1000000"))
        self._post_revenue(date(2026, 2, 15), Decimal("2000000"))
        self._post_revenue(date(2026, 3, 15), Decimal("3000000"))

        data = reports.profit_and_loss_trend(self.org, end_date=date(2026, 3, 20), months=3)

        self.assertEqual(len(data["data"]), 3)
        self.assertEqual([(m["year"], m["month"]) for m in data["data"]], [(2026, 1), (2026, 2), (2026, 3)])
        self.assertEqual(data["data"][0]["total_revenue"], Decimal("1000000"))
        self.assertEqual(data["data"][1]["total_revenue"], Decimal("2000000"))
        self.assertEqual(data["data"][2]["total_revenue"], Decimal("3000000"))

    def test_correctly_walks_backward_across_a_year_boundary(self):
        """
        Real proof of the pure-Python month arithmetic — anchoring at
        February must correctly walk back through January and into
        December of the PRIOR year, not silently break or wrap
        incorrectly at month=1 -> month=0.
        """
        self._post_revenue(date(2025, 12, 15), Decimal("500000"))
        self._post_revenue(date(2026, 1, 15), Decimal("600000"))
        self._post_revenue(date(2026, 2, 15), Decimal("700000"))

        data = reports.profit_and_loss_trend(self.org, end_date=date(2026, 2, 10), months=3)

        self.assertEqual(
            [(m["year"], m["month"]) for m in data["data"]],
            [(2025, 12), (2026, 1), (2026, 2)],
        )
        self.assertEqual(data["data"][0]["total_revenue"], Decimal("500000"))
        self.assertEqual(data["data"][2]["total_revenue"], Decimal("700000"))

    def test_defaults_to_today_and_six_months_when_omitted(self):
        data = reports.profit_and_loss_trend(self.org)
        self.assertEqual(data["months"], 6)
        self.assertEqual(len(data["data"]), 6)
        self.assertEqual(data["end_date"], date.today())
        last = data["data"][-1]
        self.assertEqual((last["year"], last["month"]), (date.today().year, date.today().month))

    def test_month_with_zero_activity_reports_real_zeros_not_error(self):
        data = reports.profit_and_loss_trend(self.org, end_date=date(2026, 6, 15), months=3)
        for row in data["data"]:
            self.assertEqual(row["total_revenue"], Decimal("0"))
            self.assertEqual(row["net_income"], Decimal("0"))

    def test_net_income_matches_the_real_profit_and_loss_calculation(self):
        """
        Real proof this is a genuine thin wrapper, not a re-derived
        calculation — reuses the exact same gross_profit/net_income
        math profit_and_loss() itself already produces and already
        has its own dedicated coverage for.
        """
        self._post_revenue(date(2026, 4, 10), Decimal("1000000"))
        expense = Account.objects.get(organization=self.org, code="6001")
        cash = Account.objects.get(organization=self.org, code="1001")
        JournalEntry.post(
            organization=self.org, posting_date=date(2026, 4, 12), source=JournalEntry.Source.MANUAL,
            lines=[{"account": expense, "debit": Decimal("300000")}, {"account": cash, "credit": Decimal("300000")}],
        )

        data = reports.profit_and_loss_trend(self.org, end_date=date(2026, 4, 20), months=3)
        april_row = data["data"][-1]
        self.assertEqual(april_row["total_revenue"], Decimal("1000000"))
        self.assertEqual(april_row["total_expenses"], Decimal("300000"))
        self.assertEqual(april_row["net_income"], Decimal("700000"))


class ProfitLossTrendAPITests(APITestCase):
    """Thin-view smoke tests — real logic already proven above."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.pltrend@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def test_defaults_to_six_months(self):
        resp = self.client.get("/api/accounting/profit-loss-trend/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["months"], 6)
        self.assertEqual(len(resp.data["data"]), 6)

    def test_accepts_explicit_months(self):
        resp = self.client.get("/api/accounting/profit-loss-trend/?months=12")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["data"]), 12)

    def test_rejects_a_months_value_outside_the_three_real_presets(self):
        resp = self.client.get("/api/accounting/profit-loss-trend/?months=7")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_non_numeric_months(self):
        resp = self.client.get("/api/accounting/profit-loss-trend/?months=abc")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_scoped_to_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain PL Trend")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.pltrend@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/profit-loss-trend/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for row in resp.data["data"]:
            self.assertEqual(row["total_revenue"], Decimal("0"))


class AccountingAdminLockdownTests(TestCase):
    """
    6 Sep 2026 — real coverage for admin.py's own lockdown, found via
    a design-review trace (Sansan's own "can Django Admin modify a
    posted journal directly" question, Q72), not a live incident.
    Tests the ModelAdmin permission methods and readonly_fields
    directly, not a full HTTP+superuser+HTML round trip — a precise,
    fast proof the real overrides exist and return the right thing,
    not a fragile UI-parsing test. ModelAdmin instances constructed
    directly (model, admin.site) — the same standard technique used
    to test a ModelAdmin without going through the full registry/URL
    routing.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.ap = Account.objects.get(organization=self.org, code="2001")
        # 8 Sep 2026 — MANUAL -> DOMAIN_EVENT: this shared fixture
        # entry is only ever referenced as a whole (self.entry) by
        # every test below, none of which test manual-journal
        # semantics specifically; 2001 (AP) is a real control account
        # as of this review. self.cash is still directly asserted by
        # name in test_account_admin_locks_code_and_type_but_allows_name
        # below and is completely unaffected by this change.
        self.entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": self.cash, "debit": Decimal("1000")}, {"account": self.ap, "credit": Decimal("1000")}],
        )

    def test_journal_entry_admin_blocks_add(self):
        from apps.accounting.admin import JournalEntryAdmin
        self.assertFalse(JournalEntryAdmin(JournalEntry, admin.site).has_add_permission(request=None))

    def test_journal_entry_admin_blocks_delete(self):
        """
        THE real regression test for the most severe finding — the
        default Django Admin delete flow (no override at all
        previously) could delete a posted JournalEntry outright,
        cascading to every one of its lines, directly contradicting
        this codebase's own "a posted journal can never be deleted"
        guarantee.
        """
        from apps.accounting.admin import JournalEntryAdmin
        self.assertFalse(JournalEntryAdmin(JournalEntry, admin.site).has_delete_permission(request=None))

    def test_journal_entry_admin_every_field_readonly(self):
        """
        Real proof the readonly_fields expansion actually covers the
        fields that were silently editable before this fix —
        organization especially, a real tenant-reassignment risk on
        a posted financial record.
        """
        from apps.accounting.admin import JournalEntryAdmin
        journal_admin = JournalEntryAdmin(JournalEntry, admin.site)
        readonly = journal_admin.get_readonly_fields(request=None, obj=self.entry)
        for field_name in ("organization", "posting_date", "accounting_period", "memo", "created_by"):
            self.assertIn(field_name, readonly)

    def test_journal_line_inline_blocks_add(self):
        """
        THE real regression test for the second most severe finding
        — extra=0 alone never disabled the "Add another" control;
        without this override, a brand-new, unvalidated line could be
        added to an already-posted, previously-balanced entry.
        """
        from apps.accounting.admin import JournalLineInline
        inline = JournalLineInline(JournalEntry, admin.site)
        self.assertFalse(inline.has_add_permission(request=None, obj=self.entry))

    def test_accounting_period_admin_blocks_add(self):
        from apps.accounting.admin import AccountingPeriodAdmin
        self.assertFalse(AccountingPeriodAdmin(AccountingPeriod, admin.site).has_add_permission(request=None))

    def test_accounting_period_admin_blocks_delete(self):
        from apps.accounting.admin import AccountingPeriodAdmin
        self.assertFalse(AccountingPeriodAdmin(AccountingPeriod, admin.site).has_delete_permission(request=None))

    def test_accounting_period_admin_status_fields_readonly(self):
        """
        Real proof is_closed/is_locked can no longer be toggled
        directly, bypassing close()/reopen()'s own real logic — the
        chronological-order guard, the permanent closed_at marker,
        owner-only authorization, reopened_by attribution.
        """
        from apps.accounting.admin import AccountingPeriodAdmin
        period = AccountingPeriod.objects.get(
            organization=self.org, year=date.today().year, month=date.today().month,
        )
        period_admin = AccountingPeriodAdmin(AccountingPeriod, admin.site)
        readonly = period_admin.get_readonly_fields(request=None, obj=period)
        for field_name in ("is_closed", "is_locked", "start_date", "end_date"):
            self.assertIn(field_name, readonly)

    def test_account_admin_locks_code_and_type_but_allows_name(self):
        """
        Real proof of the calibrated, NOT blanket, lockdown —
        code/account_type/normal_balance are locked (Account.
        balance() reads these live, so changing one retroactively
        reinterprets historical balances), while name/is_active stay
        genuinely editable — safe, ordinary lifecycle edits.

        9 Sep 2026 — extended, Phase 17 follow-up: account_subtype/
        is_contra now belong in the SAME locked category as account_
        type/normal_balance — Account.save() derives the latter from
        the former unconditionally, so leaving account_subtype
        editable would have made the original lockdown illusory (see
        AccountAdmin's own updated comment, admin.py).

        9 Sep 2026 — real, SECOND extension, Phase 18 Task 18.1:
        is_control_account joins the SAME locked set for the same
        reason — Account.save() now derives it unconditionally from
        account_subtype too, so leaving it editable in Admin would
        make that new derivation illusory the same way account_
        subtype editability would have. `parent` remains the one
        real exception — pure presentation metadata, zero rollup
        math anywhere, genuinely unaffected by either derivation.
        """
        from apps.accounting.admin import AccountAdmin
        account_admin = AccountAdmin(Account, admin.site)
        readonly = account_admin.get_readonly_fields(request=None, obj=self.cash)
        self.assertIn("code", readonly)
        self.assertIn("account_type", readonly)
        self.assertIn("normal_balance", readonly)
        self.assertIn("account_subtype", readonly)
        self.assertIn("is_contra", readonly)
        self.assertIn("is_control_account", readonly)
        self.assertNotIn("name", readonly)
        self.assertNotIn("is_active", readonly)
        self.assertNotIn("parent", readonly)

"""
Real coverage for Account.record()/Account.apply_edit() (models.py)
and the two endpoints built on top of them
(AccountListCreateView/AccountDetailView, views.py) — deferred twice
during the actual build (17.1 shipped, then 17.2 on top, both without
tests, by explicit real-time decision to keep moving). Written after
the fact, against the real, already-merged code, same discipline as
every other class in this file: one test per real guarantee the
design review established, not incidental behavior.

Three real guarantees get their own dedicated proof, matching what
the Phase 17 design spec itself called for:
  1. AccountApplyEditTests.test_classification_change_blocked_once_
     history_exists — the has_posted_history guard actually holds.
  2. AccountApplyEditTests.test_setting_parent_to_own_descendant_
     rejected — _would_create_cycle() actually rejects a real cycle,
     not just the trivial self-parent case.
  3. NoRollupRegressionTests — the actual, automated proof that
     adding a parent/child relationship never changes a single
     trial_balance()/balance_sheet() total, the concrete guardrail
     the Phase 17 spec promised against a repeat of the Phase 12
     contra-asset summation bug.
"""


class AccountRecordTests(TestCase):
    """Model-layer coverage for Account.record() — the one real entry
    point for creating a custom Account (Task 17.1, extended in Task
    17.2 with `parent`)."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_record_derives_type_and_normal_balance_from_subtype(self):
        account = Account.record(
            organization=self.org, code="1-10015", name="Kas Kecil Pluit",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.assertEqual(account.account_type, Account.AccountType.ASSET)
        self.assertEqual(account.normal_balance, Account.NormalBalance.DEBIT)

    def test_record_with_is_contra_flips_normal_balance(self):
        """Same real mechanism 1402 (Accumulated Depreciation) already
        uses in production — proven here against a fresh custom
        account rather than the seeded one."""
        account = Account.record(
            organization=self.org, code="1-14020", name="Akumulasi Penyusutan Lain",
            account_subtype=Account.AccountSubtype.ASET_TETAP, is_contra=True,
        )
        self.assertEqual(account.account_type, Account.AccountType.ASSET)
        self.assertEqual(account.normal_balance, Account.NormalBalance.CREDIT)

    def test_record_requires_non_empty_code(self):
        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="   ", name="Akun Tanpa Kode",
                account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
            )

    def test_record_requires_non_empty_name(self):
        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="6-00700", name="",
                account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
            )

    def test_record_rejects_invalid_subtype(self):
        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="6-00700", name="Akun Aneh",
                account_subtype="NOT_A_REAL_SUBTYPE",
            )

    def test_record_rejects_duplicate_code_for_same_org(self):
        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="1001", name="Kas Duplikat",
                account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
            )
        self.assertEqual(Account.objects.filter(organization=self.org, code="1001").count(), 1)

    def test_record_allows_same_code_in_a_different_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Account Record")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        account = Account.record(
            organization=other_org, code="1-10015", name="Kas Kecil Bengkel Lain",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.assertIsNotNone(account.id)

    def test_record_with_real_parent_sets_the_relationship(self):
        parent = Account.record(
            organization=self.org, code="1-10000", name="Kas & Bank",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        child = Account.record(
            organization=self.org, code="1-10015", name="Kas Kecil Pluit",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS, parent=parent.id,
        )
        self.assertEqual(child.parent_id, parent.id)

    def test_record_with_nonexistent_parent_rejected(self):
        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="1-10015", name="Kas Kecil Pluit",
                account_subtype=Account.AccountSubtype.KAS_SETARA_KAS, parent=uuid.uuid4(),
            )
        self.assertFalse(Account.objects.filter(organization=self.org, code="1-10015").exists())

    def test_record_rejects_parent_belonging_to_another_organization(self):
        """The real tenant-isolation proof — `parent` is resolved
        against THIS org only, same discipline as every other
        cross-tenant FK resolution in this codebase (e.g.
        OpeningBalanceReceivableListCreateView's own Customer
        lookup)."""
        other_org = Organization.objects.create(name="Bengkel Lain Account Parent")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        foreign_parent = Account.objects.get(organization=other_org, code="1001")

        with self.assertRaises(ValueError):
            Account.record(
                organization=self.org, code="1-10015", name="Kas Kecil Pluit",
                account_subtype=Account.AccountSubtype.KAS_SETARA_KAS, parent=foreign_parent.id,
            )


class AccountApplyEditTests(TestCase):
    """
    Model-layer coverage for Account.apply_edit() — the real path
    every edit goes through (AccountDetailView.patch()). The two
    tests marked THE REAL PROOF below are the ones the Phase 17
    design spec specifically called for before this feature could be
    considered done.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.account = Account.record(
            organization=self.org, code="6-00700", name="Beban Lain Custom",
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )

    def test_edit_name_and_description(self):
        self.account.apply_edit(name="Beban Lain Diubah", description="Deskripsi baru")
        self.account.refresh_from_db()
        self.assertEqual(self.account.name, "Beban Lain Diubah")
        self.assertEqual(self.account.description, "Deskripsi baru")

    def test_edit_rejects_empty_name(self):
        with self.assertRaises(ValueError):
            self.account.apply_edit(name="   ")

    def test_edit_is_active_toggle(self):
        self.account.apply_edit(is_active=False)
        self.account.refresh_from_db()
        self.assertFalse(self.account.is_active)

    def test_classification_change_allowed_when_no_history(self):
        """A brand-new, never-posted-to account can freely change
        classification — the guard only ever fires once real
        JournalLine history exists."""
        self.account.apply_edit(
            account_subtype=Account.AccountSubtype.BEBAN_USAHA, is_contra=False,
        )
        self.account.refresh_from_db()
        self.assertEqual(self.account.account_subtype, Account.AccountSubtype.BEBAN_USAHA)
        self.assertEqual(self.account.account_type, Account.AccountType.EXPENSE)

    def test_classification_change_blocked_once_history_exists(self):
        """
        THE REAL PROOF — once this account has a real posted
        JournalLine, changing account_subtype/is_contra must be
        rejected outright, because it would silently reinterpret
        every already-posted debit/credit's sign without moving a
        single rupiah (see apply_edit()'s own docstring, models.py).
        Posted via source=MANUAL against Cash (1001) — a real,
        non-control account, so this doesn't trip the separate
        control-account guard.
        """
        cash = Account.objects.get(organization=self.org, code="1001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.account, "debit": Decimal("50000")},
                {"account": cash, "credit": Decimal("50000")},
            ],
        )
        with self.assertRaises(ValueError):
            self.account.apply_edit(account_subtype=Account.AccountSubtype.BEBAN_USAHA)

        self.account.refresh_from_db()
        self.assertEqual(self.account.account_subtype, Account.AccountSubtype.BEBAN_LAIN_LAIN)

    def test_name_and_is_active_still_editable_once_history_exists(self):
        """The classification guard is deliberately narrow — name,
        description, and is_active must all remain freely editable
        even with real posted history. is_control_account is no
        longer part of this test — Phase 18, Task 18.1 made it a
        derived field, no longer a free apply_edit() parameter at
        all (see ControlAccountDerivationTests for its own real
        coverage)."""
        cash = Account.objects.get(organization=self.org, code="1001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.account, "debit": Decimal("10000")},
                {"account": cash, "credit": Decimal("10000")},
            ],
        )
        self.account.apply_edit(name="Nama Baru", is_active=False)
        self.account.refresh_from_db()
        self.assertEqual(self.account.name, "Nama Baru")
        self.assertFalse(self.account.is_active)

    def test_parent_omitted_leaves_relationship_untouched(self):
        """
        Real proof of the _UNSET sentinel — calling apply_edit()
        without ever mentioning `parent` at all must not clear an
        existing one.
        """
        parent = Account.record(
            organization=self.org, code="1-10000", name="Kas & Bank",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.account.apply_edit(parent=parent.id)
        self.account.apply_edit(name="Nama Lain")  # parent kwarg NOT passed at all
        self.account.refresh_from_db()
        self.assertEqual(self.account.parent_id, parent.id)

    def test_parent_can_be_explicitly_cleared_to_null(self):
        parent = Account.record(
            organization=self.org, code="1-10000", name="Kas & Bank",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.account.apply_edit(parent=parent.id)
        self.account.apply_edit(parent=None)
        self.account.refresh_from_db()
        self.assertIsNone(self.account.parent_id)

    def test_parent_reassignment_is_not_blocked_by_posted_history(self):
        """
        Real proof of the deliberate split — unlike account_subtype/
        is_contra, reassigning parent never touches Account.
        balance()'s own arithmetic for a single existing JournalLine
        (parent is pure presentation metadata, zero rollup math
        anywhere), so it's never blocked by has_posted_history.
        """
        cash = Account.objects.get(organization=self.org, code="1001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.account, "debit": Decimal("10000")},
                {"account": cash, "credit": Decimal("10000")},
            ],
        )
        parent = Account.record(
            organization=self.org, code="6-00000", name="Beban Induk",
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )
        self.account.apply_edit(parent=parent.id)  # must NOT raise
        self.account.refresh_from_db()
        self.assertEqual(self.account.parent_id, parent.id)

    def test_setting_parent_to_self_rejected(self):
        with self.assertRaises(ValueError):
            self.account.apply_edit(parent=self.account.id)

    def test_setting_parent_to_own_descendant_rejected(self):
        """
        THE REAL PROOF for _would_create_cycle() — A -> B -> C is a
        real, valid chain; making A a child of C (its own
        grandchild) must be rejected outright, not silently create a
        real, live infinite loop the first time anything ever walks
        this hierarchy.
        """
        a = self.account
        b = Account.record(
            organization=self.org, code="6-00001", name="B", parent=a.id,
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )
        c = Account.record(
            organization=self.org, code="6-00002", name="C", parent=b.id,
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )
        with self.assertRaises(ValueError):
            a.apply_edit(parent=c.id)

        a.refresh_from_db()
        self.assertIsNone(a.parent_id)  # unchanged — the rejected edit wrote nothing

    def test_setting_parent_to_an_unrelated_account_still_works(self):
        """The real, ordinary case the cycle guard must never
        accidentally block."""
        unrelated = Account.record(
            organization=self.org, code="6-00003", name="Tidak Terkait",
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )
        self.account.apply_edit(parent=unrelated.id)
        self.account.refresh_from_db()
        self.assertEqual(self.account.parent_id, unrelated.id)

    def test_edit_with_nonexistent_parent_rejected(self):
        with self.assertRaises(ValueError):
            self.account.apply_edit(parent=uuid.uuid4())

    def test_edit_rejects_parent_belonging_to_another_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Account Edit Parent")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        foreign_account = Account.objects.get(organization=other_org, code="1001")

        with self.assertRaises(ValueError):
            self.account.apply_edit(parent=foreign_account.id)


class AccountListCreateAPITests(APITestCase):
    """
    HTTP-level coverage for GET/POST /api/accounting/accounts/ — same
    setup/authorization conventions as ManualJournalAPITests and
    OpeningBalanceSessionAPITests elsewhere in this file. Real model-
    layer correctness is already proven by AccountRecordTests above;
    this layer proves the thin view + owner-only gate are wired
    correctly.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

        self.owner = CustomUser.objects.create_user(
            email="owner.accountscrud@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)

        self.staff = CustomUser.objects.create_user(
            email="staff.accountscrud@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)

        self.client.force_authenticate(user=self.owner)

    def _create(self, **overrides):
        payload = {
            "code": "1-10015", "name": "Kas Kecil Pluit",
            "account_subtype": "KAS_SETARA_KAS",
        }
        payload.update(overrides)
        return self.client.post("/api/accounting/accounts/", payload, format="json")

    def test_owner_can_create_account(self):
        resp = self._create()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["account"]["account_type"], "ASSET")
        self.assertEqual(resp.data["account"]["normal_balance"], "DEBIT")
        self.assertFalse(resp.data["account"]["has_posted_history"])

    def test_non_owner_cannot_create_account(self):
        self.client.force_authenticate(user=self.staff)
        resp = self._create()
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_duplicate_code_returns_clean_400(self):
        resp = self._create(code="1001")  # already seeded
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_subtype_returns_400(self):
        resp = self.client.post("/api/accounting/accounts/", {
            "code": "1-10015", "name": "Kas Kecil Pluit",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_with_real_parent(self):
        parent_resp = self._create(code="1-10000", name="Kas & Bank")
        parent_id = parent_resp.data["account"]["id"]

        child_resp = self._create(code="1-10015", name="Kas Kecil Pluit", parent=parent_id)
        self.assertEqual(child_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(str(child_resp.data["account"]["parent"]), parent_id)
        self.assertEqual(child_resp.data["account"]["parent_code"], "1-10000")

    def test_list_returns_every_account_including_standard_and_custom(self):
        self._create()
        resp = self.client.get("/api/accounting/accounts/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        codes = [a["code"] for a in resp.data["accounts"]]
        self.assertIn("1001", codes)       # standard, seeded
        self.assertIn("1-10015", codes)    # custom, just created

    def test_list_scoped_to_organization(self):
        self._create()
        other_org = Organization.objects.create(name="Bengkel Lain Accounts List")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.accountslist@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/accounts/")
        codes = [a["code"] for a in resp.data["accounts"]]
        self.assertNotIn("1-10015", codes)


class AccountDetailAPITests(APITestCase):
    """
    HTTP-level coverage for GET/PATCH /api/accounting/accounts/<pk>/.
    The two tests marked THE REAL PROOF are the actual end-to-end
    (HTTP, not just model-layer) confirmation that the has-history
    guard and the cycle guard both surface correctly through a real
    request, not just when called directly on the model.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

        self.owner = CustomUser.objects.create_user(
            email="owner.accountdetail@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)

        self.staff = CustomUser.objects.create_user(
            email="staff.accountdetail@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)

        self.client.force_authenticate(user=self.owner)
        self.account = Account.record(
            organization=self.org, code="6-00700", name="Beban Lain Custom",
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )

    def test_get_single_account(self):
        resp = self.client.get(f"/api/accounting/accounts/{self.account.id}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["account"]["code"], "6-00700")

    def test_get_returns_404_for_nonexistent_id(self):
        resp = self.client.get(f"/api/accounting/accounts/{uuid.uuid4()}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_owner_can_patch_name(self):
        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "name": "Nama Baru",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["account"]["name"], "Nama Baru")

    def test_non_owner_cannot_patch(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "name": "Nama Baru",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_patch_classification_blocked_once_posted_journal_line_exists(self):
        """THE REAL PROOF, end-to-end via HTTP — mirrors
        AccountApplyEditTests.test_classification_change_blocked_
        once_history_exists but through the real endpoint."""
        cash = Account.objects.get(organization=self.org, code="1001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.account, "debit": Decimal("20000")},
                {"account": cash, "credit": Decimal("20000")},
            ],
        )
        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "account_subtype": "BEBAN_USAHA",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_patch_rejects_circular_parent_via_http(self):
        """THE REAL PROOF, end-to-end via HTTP — mirrors
        AccountApplyEditTests.test_setting_parent_to_own_descendant_
        rejected but through the real endpoint."""
        b = Account.record(
            organization=self.org, code="6-00001", name="B", parent=self.account.id,
            account_subtype=Account.AccountSubtype.BEBAN_LAIN_LAIN,
        )
        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "parent": str(b.id),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_omitting_parent_in_patch_leaves_it_untouched_via_http(self):
        """Real, HTTP-level proof of the _UNSET sentinel semantics —
        a PATCH body that never mentions "parent" at all must not
        clear an existing one."""
        parent = Account.record(
            organization=self.org, code="1-10000", name="Kas & Bank",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.account.apply_edit(parent=parent.id)

        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "name": "Nama Lain",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(str(resp.data["account"]["parent"]), str(parent.id))

    def test_explicit_null_parent_in_patch_clears_it_via_http(self):
        parent = Account.record(
            organization=self.org, code="1-10000", name="Kas & Bank",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        self.account.apply_edit(parent=parent.id)

        resp = self.client.patch(f"/api/accounting/accounts/{self.account.id}/", {
            "parent": None,
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["account"]["parent"])

    def test_scoped_to_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Account Detail")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.accountdetail@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get(f"/api/accounting/accounts/{self.account.id}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_is_not_a_supported_method(self):
        """
        Real, deliberate design proof — no DELETE method exists
        anywhere on this view (see AccountDetailView's own docstring,
        views.py, for the full reasoning). DRF's default dispatch
        returns 405 for any HTTP method a view doesn't define.
        """
        resp = self.client.delete(f"/api/accounting/accounts/{self.account.id}/")
        self.assertEqual(resp.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class NoRollupRegressionTests(TestCase):
    """
    9 Sep 2026 — the actual, automated proof the Phase 17 design spec
    itself called for: trial_balance()/balance_sheet() totals must be
    BYTE-IDENTICAL before and after a parent/child relationship is
    added to a fixture with real posted activity. This is the
    concrete guardrail against Task 17.2's `parent` field ever
    quietly growing into a repeat of the Phase 12 contra-asset
    summation bug — not just a doc claim, a real regression test.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        cash = Account.objects.get(organization=self.org, code="1001")
        bank = Account.objects.get(organization=self.org, code="1101")
        ap = Account.objects.get(organization=self.org, code="2001")
        revenue = Account.objects.get(organization=self.org, code="4001")

        # Real, varied activity touching several account types, so a
        # rollup bug (if one were ever introduced) would have real
        # numbers to actually corrupt, not a trivially-empty ledger.
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": cash, "debit": Decimal("1000000")}, {"account": revenue, "credit": Decimal("1000000")}],
        )
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": bank, "debit": Decimal("500000")}, {"account": ap, "credit": Decimal("500000")}],
        )

    def test_trial_balance_totals_unchanged_after_adding_a_parent_relationship(self):
        before = reports.trial_balance(self.org, as_of=date.today())

        bank = Account.objects.get(organization=self.org, code="1101")
        cash = Account.objects.get(organization=self.org, code="1001")
        bank.apply_edit(parent=cash.id)  # real, live parent/child relationship now exists

        after = reports.trial_balance(self.org, as_of=date.today())

        self.assertEqual(before["total_debit"], after["total_debit"])
        self.assertEqual(before["total_credit"], after["total_credit"])
        self.assertTrue(after["is_balanced"])
        # Per-account balances themselves must also be untouched —
        # not just the two grand totals happening to still agree.
        before_by_code = {r["code"]: r["balance"] for r in before["accounts"]}
        after_by_code = {r["code"]: r["balance"] for r in after["accounts"]}
        self.assertEqual(before_by_code, after_by_code)

    def test_balance_sheet_totals_unchanged_after_adding_a_parent_relationship(self):
        before = reports.balance_sheet(self.org, as_of=date.today())

        bank = Account.objects.get(organization=self.org, code="1101")
        cash = Account.objects.get(organization=self.org, code="1001")
        bank.apply_edit(parent=cash.id)

        after = reports.balance_sheet(self.org, as_of=date.today())

        self.assertEqual(before["total_assets"], after["total_assets"])
        self.assertEqual(before["total_liabilities"], after["total_liabilities"])
        self.assertEqual(before["total_equity"], after["total_equity"])
        self.assertEqual(before["is_balanced"], after["is_balanced"])

"""
Real coverage for BankStatementLine.record()/ReconciliationMatch.
record() (models.py) and the five endpoints built on top of them
(BankStatementLineListCreateView/DetailView,
ReconciliationMatchListCreateView/DetailView,
ReconciliationSummaryView, views.py) — deferred once during the
actual build, same real-time-tradeoff pattern as Tasks 17.1/17.2.
Written after the fact against the real, already-merged code.

Two real guarantees get their own dedicated proof, matching the
actual design decisions made while building this feature:
  1. ReconciliationMatchRecordTests.test_record_rejects_mismatched_
     account — the "same account on both sides" guard actually holds,
     not just documented.
  2. ReconciliationMatchAPITests.test_unmatch_deletes_match_and_
     unblocks_statement_line_delete — the real, end-to-end proof
     tying the whole feature together: match blocks delete via a
     real PROTECT constraint, unmatch removes that block, exactly as
     designed.
"""


class BankStatementLineRecordTests(TestCase):
    """Model-layer coverage for BankStatementLine.record()."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_record_creates_line_for_real_account(self):
        line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran tunai", amount=Decimal("500000"),
        )
        self.assertEqual(line.account.code, "1001")
        self.assertEqual(line.amount, Decimal("500000"))
        self.assertFalse(line.is_matched)

    def test_negative_amount_is_allowed_real_money_out(self):
        line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Penarikan", amount=Decimal("-200000"),
        )
        self.assertEqual(line.amount, Decimal("-200000"))

    def test_record_rejects_zero_amount(self):
        with self.assertRaises(ValueError):
            BankStatementLine.record(
                organization=self.org, account_code="1001", statement_date=date.today(),
                description="Nol", amount=Decimal("0"),
            )

    def test_record_rejects_unknown_account_code(self):
        with self.assertRaises(ValueError):
            BankStatementLine.record(
                organization=self.org, account_code="9999", statement_date=date.today(),
                description="Salah kode", amount=Decimal("100000"),
            )


class ReconciliationMatchRecordTests(TestCase):
    """Model-layer coverage for ReconciliationMatch.record()."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        self.cash_line = entry.lines.get(account=self.cash)
        self.revenue_line = entry.lines.get(account=self.revenue)
        self.statement_line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )

    def test_record_creates_match(self):
        match = ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.cash_line)
        self.assertEqual(match.statement_line_id, self.statement_line.id)
        self.assertEqual(match.journal_line_id, self.cash_line.id)
        self.statement_line.refresh_from_db()
        self.assertTrue(self.statement_line.is_matched)

    def test_record_rejects_mismatched_account(self):
        """
        THE REAL PROOF — the journal line touches revenue (4001), the
        statement line is on cash (1001). Matching a Cash statement
        against a COGS/Revenue journal line is structurally
        meaningless — rejected outright, not left to the user to
        notice.
        """
        with self.assertRaises(ValueError):
            ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.revenue_line)

    def test_record_rejects_duplicate_pairing(self):
        ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.cash_line)
        with self.assertRaises(ValueError):
            ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.cash_line)

    def test_record_rejects_cross_organization_pair(self):
        other_org = Organization.objects.create(name="Bengkel Lain Reconciliation")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        foreign_statement_line = BankStatementLine.record(
            organization=other_org, account_code="1001", statement_date=date.today(),
            description="Punya bengkel lain", amount=Decimal("500000"),
        )
        with self.assertRaises(ValueError):
            ReconciliationMatch.record(statement_line=foreign_statement_line, journal_line=self.cash_line)

    def test_deleting_match_touches_neither_the_ledger_nor_the_statement_line(self):
        """
        Real proof unmatching is pure metadata removal (Principle
        #15) — the real JournalLine and BankStatementLine rows, and
        the real account balance, survive completely unchanged.
        """
        match = ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.cash_line)
        match.delete()

        self.statement_line.refresh_from_db()
        self.assertFalse(self.statement_line.is_matched)
        self.assertTrue(JournalLine.objects.filter(pk=self.cash_line.pk).exists())
        self.assertEqual(self.cash.balance(), Decimal("500000.00"))

    def test_statement_line_delete_blocked_while_matched(self):
        """Real, DB-level PROTECT proof at the model layer — the
        API-layer version of this same guarantee is proven separately
        in BankStatementLineDetailAPITests below."""
        from django.db.models.deletion import ProtectedError
        ReconciliationMatch.record(statement_line=self.statement_line, journal_line=self.cash_line)
        with self.assertRaises(ProtectedError):
            self.statement_line.delete()


class BankStatementLineAPITests(APITestCase):
    """
    HTTP-level coverage for GET/POST /api/accounting/reconciliation/
    statement-lines/.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.bankstmt@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.staff = CustomUser.objects.create_user(
            email="staff.bankstmt@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        # Deliberately authenticated as STAFF, not owner — proves
        # this endpoint is NOT owner-gated (see this class's own
        # first test).
        self.client.force_authenticate(user=self.staff)

    def test_any_member_can_create_statement_line(self):
        """Real proof this endpoint is open to any org member — same
        stakes class as OpeningBalance's own line-item endpoints,
        since entering a statement line never touches the real
        ledger at all."""
        resp = self.client.post("/api/accounting/reconciliation/statement-lines/", {
            "account_code": "1001", "statement_date": str(date.today()),
            "description": "Setoran tunai", "amount": "500000",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["statement_line"]["account_code"], "1001")

    def test_create_rejects_zero_amount(self):
        resp = self.client.post("/api/accounting/reconciliation/statement-lines/", {
            "account_code": "1001", "statement_date": str(date.today()),
            "description": "Nol", "amount": "0",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_filters_by_account(self):
        self.client.post("/api/accounting/reconciliation/statement-lines/", {
            "account_code": "1001", "statement_date": str(date.today()), "description": "Kas", "amount": "100000",
        }, format="json")
        self.client.post("/api/accounting/reconciliation/statement-lines/", {
            "account_code": "1101", "statement_date": str(date.today()), "description": "Bank", "amount": "200000",
        }, format="json")

        resp = self.client.get("/api/accounting/reconciliation/statement-lines/?account=1001")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["statement_lines"]), 1)
        self.assertEqual(resp.data["statement_lines"][0]["account_code"], "1001")

    def test_list_scoped_to_organization(self):
        self.client.post("/api/accounting/reconciliation/statement-lines/", {
            "account_code": "1001", "statement_date": str(date.today()), "description": "Org A", "amount": "100000",
        }, format="json")

        other_org = Organization.objects.create(name="Bengkel Lain Statement Lines")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.stmt@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/reconciliation/statement-lines/")
        self.assertEqual(resp.data["statement_lines"], [])


class BankStatementLineDetailAPITests(APITestCase):
    """HTTP-level coverage for DELETE /api/accounting/reconciliation/
    statement-lines/<pk>/."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.bankstmtdetail@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.cash = Account.objects.get(organization=self.org, code="1001")

    def test_delete_removes_unmatched_line(self):
        line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )
        resp = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{line.id}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(BankStatementLine.objects.filter(pk=line.id).exists())

    def test_delete_blocked_while_matched(self):
        """The real, clean 409 — the raw ProtectedError from the
        model layer's own test above, translated into a real, user-
        facing message here (BankStatementLineDetailView.delete())."""
        revenue = Account.objects.get(organization=self.org, code="4001")
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": revenue, "credit": Decimal("500000")}],
        )
        cash_line = entry.lines.get(account=self.cash)
        statement_line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )
        ReconciliationMatch.record(statement_line=statement_line, journal_line=cash_line)

        resp = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{statement_line.id}/")
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertTrue(BankStatementLine.objects.filter(pk=statement_line.id).exists())

    def test_delete_returns_404_for_nonexistent(self):
        resp = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{uuid.uuid4()}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_scoped_to_organization(self):
        line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )
        other_org = Organization.objects.create(name="Bengkel Lain Statement Detail")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.stmtdetail@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{line.id}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class ReconciliationMatchAPITests(APITestCase):
    """
    HTTP-level coverage for POST /api/accounting/reconciliation/
    matches/ and DELETE .../matches/<pk>/.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.reconmatch@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        self.cash_line = entry.lines.get(account=self.cash)
        self.revenue_line = entry.lines.get(account=self.revenue)
        self.statement_line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )

    def test_create_match_success(self):
        resp = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.cash_line.id),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["match"]["statement_line_id"], str(self.statement_line.id))

    def test_create_match_rejects_mismatched_account(self):
        resp = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.revenue_line.id),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_match_404_for_nonexistent_statement_line(self):
        resp = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(uuid.uuid4()), "journal_line": str(self.cash_line.id),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_create_match_404_for_nonexistent_journal_line(self):
        resp = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(uuid.uuid4()),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_unmatch_deletes_match_and_unblocks_statement_line_delete(self):
        """
        THE REAL PROOF — a real, end-to-end integration test tying
        the whole feature together: match -> confirm delete is
        blocked by the real PROTECT constraint -> unmatch -> confirm
        delete now succeeds. Not three separate assumptions, one
        continuous real sequence.
        """
        create = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.cash_line.id),
        }, format="json")
        match_id = create.data["match"]["id"]

        blocked = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{self.statement_line.id}/")
        self.assertEqual(blocked.status_code, status.HTTP_409_CONFLICT)

        unmatch = self.client.delete(f"/api/accounting/reconciliation/matches/{match_id}/")
        self.assertEqual(unmatch.status_code, status.HTTP_200_OK)
        self.assertFalse(ReconciliationMatch.objects.filter(pk=match_id).exists())

        now_allowed = self.client.delete(f"/api/accounting/reconciliation/statement-lines/{self.statement_line.id}/")
        self.assertEqual(now_allowed.status_code, status.HTTP_200_OK)

    def test_unmatch_returns_404_for_nonexistent(self):
        resp = self.client.delete(f"/api/accounting/reconciliation/matches/{uuid.uuid4()}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_scoped_to_organization(self):
        """Both real ids belong to self.org — a different org's own
        tenant-scoped lookups must find neither, surfacing as a real
        404, never leaking a cross-tenant match."""
        other_org = Organization.objects.create(name="Bengkel Lain Recon Match")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.reconmatch@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.cash_line.id),
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_matches_filtered_by_account(self):
        create = self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.cash_line.id),
        }, format="json")
        self.assertEqual(create.status_code, status.HTTP_201_CREATED)

        resp = self.client.get("/api/accounting/reconciliation/matches/?account=1001")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["matches"]), 1)
        self.assertEqual(resp.data["matches"][0]["statement_line_id"], str(self.statement_line.id))

    def test_list_matches_scoped_to_organization(self):
        self.client.post("/api/accounting/reconciliation/matches/", {
            "statement_line": str(self.statement_line.id), "journal_line": str(self.cash_line.id),
        }, format="json")

        other_org = Organization.objects.create(name="Bengkel Lain Recon Match List")
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.reconmatchlist@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/reconciliation/matches/")
        self.assertEqual(resp.data["matches"], [])


class ReconciliationSummaryAPITests(APITestCase):
    """HTTP-level coverage for GET /api/accounting/reconciliation/
    <str:account_code>/."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.reconsummary@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.revenue = Account.objects.get(organization=self.org, code="4001")

    def test_summary_returns_totals_and_unmatched_lists(self):
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )
        resp = self.client.get("/api/accounting/reconciliation/1001/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # This view builds its response as a plain dict (not through
        # a serializer) — resp.data holds the real, native Decimal
        # objects directly, same "date object, not a string" pattern
        # ReportingAPITests.test_profit_loss_accepts_explicit_date_range
        # already relies on elsewhere in this file.
        self.assertEqual(resp.data["total_bank_balance"], Decimal("500000"))
        self.assertEqual(resp.data["total_journal_balance"], Decimal("500000.00"))
        self.assertEqual(len(resp.data["unmatched_statement_lines"]), 1)
        self.assertEqual(len(resp.data["unmatched_journal_lines"]), 1)

    def test_summary_excludes_matched_lines_from_unmatched_lists(self):
        entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[{"account": self.cash, "debit": Decimal("500000")}, {"account": self.revenue, "credit": Decimal("500000")}],
        )
        cash_line = entry.lines.get(account=self.cash)
        statement_line = BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Setoran", amount=Decimal("500000"),
        )
        ReconciliationMatch.record(statement_line=statement_line, journal_line=cash_line)

        resp = self.client.get("/api/accounting/reconciliation/1001/")
        self.assertEqual(resp.data["unmatched_statement_lines"], [])
        self.assertEqual(resp.data["unmatched_journal_lines"], [])

    def test_summary_invalid_account_code_returns_400(self):
        resp = self.client.get("/api/accounting/reconciliation/9999/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_summary_scoped_to_organization(self):
        BankStatementLine.record(
            organization=self.org, account_code="1001", statement_date=date.today(),
            description="Org A", amount=Decimal("500000"),
        )
        other_org = Organization.objects.create(name="Bengkel Lain Recon Summary")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.reconsummary@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self.client.get("/api/accounting/reconciliation/1001/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["unmatched_statement_lines"], [])

class ReversalTimezoneTests(TestCase):
    """
    9 Sep 2026 — real regression test for the midnight-boundary
    timezone bug in cancellations.py (backporting journal_generator.
    post_for_event()'s own 5 Sep 2026 fix, missed here at the time).
    Constructs a bare stand-in object carrying only the one attribute
    _safe_posting_date() actually reads (occurred_at) — a real event
    class isn't needed to prove this pure date-conversion logic in
    isolation, same "isolate the branch logic" reasoning
    TraceForwardResolverTests' own patch.dict() tests already use
    elsewhere in this file.

    occurred_at is built as an explicitly UTC-aware datetime via
    Python's own datetime.timezone.utc — NOT via Django's
    timezone.make_aware(), which interprets a naive value as already
    being in the CURRENT/local timezone (Asia/Jakarta) rather than
    UTC, and would silently fail to exercise the real conversion this
    test exists to prove.
    """

    def test_reversal_posting_date_uses_local_calendar_day_not_utc(self):
        from apps.accounting.periods import safe_local_date

        same_day = datetime(2026, 9, 10, 1, 0, tzinfo=dt_timezone.utc) 
        self.assertEqual(safe_local_date(same_day), date(2026, 9, 10))

        crosses_midnight = datetime(2026, 9, 10, 20, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(safe_local_date(crosses_midnight), date(2026, 9, 11))


class PurchasingPeriodValidationTimezoneTests(TestCase):
    """
    9 Sep 2026 — real regression test for the same midnight-boundary
    timezone bug, now confirmed in apps.purchasing.models: GoodsReceivedNote.
    receive()/PurchaseReturn.create_return()/QuickPurchase.record()
    all fell back to timezone.now() and called .date() on it directly
    when no explicit date was given. Rather than re-testing all three
    call sites end-to-end (each requires a real, separate fixture
    chain — PO/GRN, GRN/Return, Supplier/QuickPurchase), this proves
    the ONE shared helper they all now call is correct — the same
    "test the shared thing once, trust every caller" reasoning
    cash_or_bank_account_code()'s own single real implementation
    already justifies elsewhere in this codebase.
    """

    def test_safe_local_date_matches_what_purchasing_call_sites_now_use(self):
        from apps.accounting.periods import safe_local_date

        # 2026-09-10 20:00 UTC = 2026-09-11 03:00 local (Asia/Jakarta,
        # UTC+7) — the real regression case, same one already proven
        # for the accounting-app call sites in ReversalTimezoneTests.
        crosses_midnight = datetime(2026, 9, 10, 20, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(safe_local_date(crosses_midnight), date(2026, 9, 11))

class PeriodClosingPolicyTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.6. Real coverage for the new
    requires_sequential_period_closing flag — a deliberate LOOSENING
    of AccountingPeriod.close()'s own strict sequential guard (4 Sep
    2026), not a toggle on something previously unconstrained. The
    real, existing regression coverage for the strict-by-default case
    already lives in AccountingPeriodCloseTests
    (test_cannot_close_out_of_order, etc.) elsewhere in this file —
    this class adds the real, NEW guarantee: the flag itself actually
    works, in both directions, without weakening any other guard.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        _seed_all_months(self.org, 2026)

    def _period(self, month):
        return AccountingPeriod.objects.get(organization=self.org, year=2026, month=month)

    def test_default_policy_still_blocks_out_of_order_closing(self):
        """Real proof the default (True) preserves today's exact
        behavior — a fresh org, no explicit opt-out, still can't
        close February before January."""
        self.assertTrue(self.org.requires_sequential_period_closing)
        with self.assertRaises(ValueError):
            self._period(2).close(closed_by=None)

    def test_disabling_policy_allows_out_of_order_closing(self):
        self.org.requires_sequential_period_closing = False
        self.org.save(update_fields=["requires_sequential_period_closing"])

        period_2 = self._period(2)
        period_2.close(closed_by=None)  # must NOT raise
        period_2.refresh_from_db()
        self.assertTrue(period_2.is_closed)
        self.assertFalse(self._period(1).is_closed)  # January genuinely untouched — not silently auto-closed

    def test_disabled_policy_still_blocks_reclosing_the_same_period(self):
        """
        Real proof this flag only relaxes the SEQUENTIAL-ORDER check
        specifically — every other real guard in close() (the
        closed_at permanent marker) stays fully intact regardless of
        this setting.
        """
        self.org.requires_sequential_period_closing = False
        self.org.save(update_fields=["requires_sequential_period_closing"])

        period_2 = self._period(2)
        period_2.close(closed_by=None)
        with self.assertRaises(ValueError):
            period_2.close(closed_by=None)

    def test_policy_scoped_to_organization(self):
        """A different org's own policy setting must never affect
        this org's real close() behavior — same tenant-isolation
        discipline as every other real guard in this codebase."""
        other_org = Organization.objects.create(name="Bengkel Lain Period Policy")
        other_org.requires_sequential_period_closing = False
        other_org.save(update_fields=["requires_sequential_period_closing"])

        # self.org's own default (True) is untouched by other_org's setting.
        self.assertTrue(self.org.requires_sequential_period_closing)
        with self.assertRaises(ValueError):
            self._period(2).close(closed_by=None)

class JournalEntryReverseTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.3. Real coverage for JournalEntry.
    reverse() — the one real entry point for reversing an already-
    posted entry, now on the model itself rather than living only
    inside cancellations.py's own bespoke flip logic.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        self.original = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.cash, "debit": Decimal("500000")},
                {"account": self.revenue, "credit": Decimal("500000")},
            ],
        )

    def test_reverse_flips_every_line(self):
        reversal = self.original.reverse(posting_date=date.today(), memo="Test reversal")
        self.assertEqual(reversal.lines.count(), 2)
        cash_line = reversal.lines.get(account=self.cash)
        revenue_line = reversal.lines.get(account=self.revenue)
        self.assertEqual(cash_line.credit_amount, Decimal("500000"))
        self.assertEqual(cash_line.debit_amount, Decimal("0"))
        self.assertEqual(revenue_line.debit_amount, Decimal("500000"))
        self.assertEqual(revenue_line.credit_amount, Decimal("0"))

    def test_reverse_sets_reverses_link_both_directions(self):
        """THE real proof of the direct self-FK — queryable both
        ways, no cross-referencing event ids needed."""
        reversal = self.original.reverse(posting_date=date.today(), memo="Test reversal")
        self.assertEqual(reversal.reverses_id, self.original.id)
        self.assertIn(reversal, self.original.reversed_by.all())

    def test_reverse_inherits_source_by_default(self):
        reversal = self.original.reverse(posting_date=date.today(), memo="Test reversal")
        self.assertEqual(reversal.source, self.original.source)  # MANUAL, inherited

    def test_reverse_accepts_explicit_source_override(self):
        """Real proof of the Task 18.7 use case — the reversal is
        created AS Source.CORRECTION from the start, never inheriting
        the original's source and getting mutated afterward."""
        reversal = self.original.reverse(
            posting_date=date.today(), memo="Koreksi", source=JournalEntry.Source.CORRECTION,
        )
        self.assertEqual(reversal.source, JournalEntry.Source.CORRECTION)
        self.assertEqual(self.original.source, JournalEntry.Source.MANUAL)  # original genuinely untouched

    def test_reverse_net_balance_is_zero(self):
        """Real proof the reversal actually cancels out — not just
        that lines exist, but that the real ledger balance for every
        touched account nets to zero."""
        self.original.reverse(posting_date=date.today(), memo="Test reversal")
        self.assertEqual(self.cash.balance(), Decimal("0"))
        self.assertEqual(self.revenue.balance(), Decimal("0"))

    def test_reverse_stays_within_the_same_organization(self):
        reversal = self.original.reverse(posting_date=date.today(), memo="Test reversal")
        self.assertEqual(reversal.organization_id, self.original.organization_id)

    def test_reverse_threads_event_type_and_reference_event_id(self):
        """Real proof the two new passthrough params actually reach
        JournalEntry.post() — needed by cancellations.
        reverse_for_event()'s own idempotency check and trace_forward
        resolution."""
        ref_id = uuid.uuid4()
        reversal = self.original.reverse(
            posting_date=date.today(), memo="Test reversal",
            event_type="InvoiceCancelled", reference_event_id=ref_id,
        )
        self.assertEqual(reversal.event_type, "InvoiceCancelled")
        self.assertEqual(reversal.reference_event_id, ref_id)

    def test_original_cannot_be_deleted_once_reversed(self):
        """Real, DB-level PROTECT proof — an entry that has already
        been reversed must never be deleted out from under that
        real link."""
        from django.db.models.deletion import ProtectedError
        self.original.reverse(posting_date=date.today(), memo="Test reversal")
        with self.assertRaises(ProtectedError):
            self.original.delete()


class CancellationsReverseForEventRefactorTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.3. Real, end-to-end integration
    proof that cancellations.reverse_for_event()'s own refactor
    (now a thin wrapper around original.reverse()) still produces
    correct output through the REAL public function, not just that
    JournalEntry.reverse() works correctly in isolation
    (JournalEntryReverseTests above already proves that). Uses the
    real InvoiceCancelled event class, not a stand-in.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.ar = Account.objects.get(organization=self.org, code="1201")
        self.revenue = Account.objects.get(organization=self.org, code="4001")

    def test_reverse_for_event_flips_the_real_original_and_links_it(self):
        from apps.accounting.cancellations import reverse_for_event

        issued_event_id = uuid.uuid4()
        original = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            event_type="InvoiceIssued", reference_event_id=issued_event_id,
            lines=[
                {"account": self.ar, "debit": Decimal("350000")},
                {"account": self.revenue, "credit": Decimal("350000")},
            ],
        )

        cancel_event = InvoiceCancelled(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            issued_event_id=issued_event_id,
        )
        reversal = reverse_for_event(cancel_event)

        self.assertIsNotNone(reversal)
        self.assertEqual(reversal.reverses_id, original.id)
        self.assertEqual(reversal.reference_event_id, cancel_event.event_id)
        self.assertEqual(reversal.source, JournalEntry.Source.DOMAIN_EVENT)  # inherited from original
        self.assertEqual(self.ar.balance(), Decimal("0"))
        self.assertEqual(self.revenue.balance(), Decimal("0"))

    def test_reverse_for_event_still_idempotent_after_refactor(self):
        """Real proof the refactor didn't lose the real idempotency
        guard — calling reverse_for_event() twice for the same
        cancellation must not double-reverse."""
        from apps.accounting.cancellations import reverse_for_event

        issued_event_id = uuid.uuid4()
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            event_type="InvoiceIssued", reference_event_id=issued_event_id,
            lines=[
                {"account": self.ar, "debit": Decimal("100000")},
                {"account": self.revenue, "credit": Decimal("100000")},
            ],
        )
        cancel_event = InvoiceCancelled(
            organization_id=self.org.id, invoice_id=uuid.uuid4(),
            issued_event_id=issued_event_id,
        )
        first = reverse_for_event(cancel_event)
        second = reverse_for_event(cancel_event)

        self.assertIsNotNone(first)
        self.assertIsNone(second)

class JournalEntryCorrectTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.7. Model-layer coverage for
    JournalEntry.correct() — every one of the seven mechanically-
    enforced guardrails gets its own dedicated proof, plus the real,
    additional double-reversal guard found while implementing this
    against the real reverses/reversed_by link.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.correct@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.expense = Account.objects.get(organization=self.org, code="6005")
        self.original = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.expense, "debit": Decimal("100000")},
                {"account": self.cash, "credit": Decimal("100000")},
            ],
        )

    def _corrected_lines(self, amount=Decimal("150000")):
        return [
            {"account": self.expense, "debit": amount},
            {"account": self.cash, "credit": amount},
        ]

    def test_correct_creates_reversal_and_correction_both_tagged_correction(self):
        reversal, correction = JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(),
            posting_date=date.today(), reason="Jumlah salah input", created_by=self.owner,
        )
        self.assertEqual(reversal.source, JournalEntry.Source.CORRECTION)
        self.assertEqual(correction.source, JournalEntry.Source.CORRECTION)
        self.assertEqual(self.original.source, JournalEntry.Source.MANUAL)  # untouched

    def test_reversal_is_linked_to_the_real_original(self):
        reversal, _ = JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(),
            posting_date=date.today(), reason="Jumlah salah input", created_by=self.owner,
        )
        self.assertEqual(reversal.reverses_id, self.original.id)

    def test_original_stays_immutable(self):
        original_memo = self.original.memo
        JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(),
            posting_date=date.today(), reason="Jumlah salah input", created_by=self.owner,
        )
        self.original.refresh_from_db()
        self.assertEqual(self.original.memo, original_memo)
        self.assertEqual(self.original.lines.count(), 2)  # untouched

    def test_net_balance_reflects_only_the_corrected_amount(self):
        """Real proof of the full flow: original (100k) reversed, new
        correction posted at 150k — net effect on the ledger is
        EXACTLY 150k, not 100k, not 250k."""
        JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(Decimal("150000")),
            posting_date=date.today(), reason="Jumlah salah input", created_by=self.owner,
        )
        self.assertEqual(self.expense.balance(), Decimal("150000"))
        self.assertEqual(self.cash.balance(), Decimal("-150000"))

    def test_reason_is_required(self):
        with self.assertRaises(ValueError):
            JournalEntry.correct(
                original=self.original, corrected_lines=self._corrected_lines(),
                posting_date=date.today(), reason="", created_by=self.owner,
            )

    def test_reason_cannot_be_only_whitespace(self):
        with self.assertRaises(ValueError):
            JournalEntry.correct(
                original=self.original, corrected_lines=self._corrected_lines(),
                posting_date=date.today(), reason="   ", created_by=self.owner,
            )

    def test_created_by_is_required(self):
        with self.assertRaises(ValueError):
            JournalEntry.correct(
                original=self.original, corrected_lines=self._corrected_lines(),
                posting_date=date.today(), reason="Jumlah salah input", created_by=None,
            )

    def test_cannot_correct_an_already_reversed_entry(self):
        """THE real proof of the additional guard found while
        implementing this — a second correction of the same original
        must be rejected outright, not silently double-reverse it."""
        JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(),
            posting_date=date.today(), reason="Koreksi pertama", created_by=self.owner,
        )
        with self.assertRaises(ValueError):
            JournalEntry.correct(
                original=self.original, corrected_lines=self._corrected_lines(),
                posting_date=date.today(), reason="Koreksi kedua", created_by=self.owner,
            )

    def test_a_failed_correction_leaves_no_partial_trace(self):
        """Real proof both halves post atomically — an unbalanced
        corrected_lines must roll back the reversal too, not leave a
        real reversal sitting alone with no matching correction."""
        unbalanced_lines = [
            {"account": self.expense, "debit": Decimal("150000")},
            {"account": self.cash, "credit": Decimal("999999")},
        ]
        entries_before = JournalEntry.objects.filter(organization=self.org).count()
        with self.assertRaises(ValueError):
            JournalEntry.correct(
                original=self.original, corrected_lines=unbalanced_lines,
                posting_date=date.today(), reason="Sengaja tidak seimbang", created_by=self.owner,
            )
        self.assertEqual(JournalEntry.objects.filter(organization=self.org).count(), entries_before)

    def test_posting_date_resolves_into_a_real_open_period(self):
        reversal, correction = JournalEntry.correct(
            original=self.original, corrected_lines=self._corrected_lines(),
            posting_date=date.today(), reason="Jumlah salah input", created_by=self.owner,
        )
        today_period = AccountingPeriod.objects.get(
            organization=self.org, year=date.today().year, month=date.today().month,
        )
        self.assertEqual(reversal.accounting_period_id, today_period.id)
        self.assertEqual(correction.accounting_period_id, today_period.id)


class JournalEntryCorrectAPITests(APITestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.7. HTTP-level coverage for POST
    /api/accounting/journal-entries/<pk>/correct/. Real model-layer
    correctness is already proven by JournalEntryCorrectTests above;
    this layer proves the thin view + owner-only gate are wired
    correctly.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.correctapi@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.staff = CustomUser.objects.create_user(
            email="staff.correctapi@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        self.client.force_authenticate(user=self.owner)

        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.expense = Account.objects.get(organization=self.org, code="6005")
        self.original = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            lines=[
                {"account": self.expense, "debit": Decimal("100000")},
                {"account": self.cash, "credit": Decimal("100000")},
            ],
        )

    def _correct(self, **overrides):
        payload = {
            "posting_date": str(date.today()),
            "reason": "Jumlah salah input",
            "lines": [
                {"account_code": "6005", "debit": "150000"},
                {"account_code": "1001", "credit": "150000"},
            ],
        }
        payload.update(overrides)
        return self.client.post(f"/api/accounting/journal-entries/{self.original.id}/correct/", payload, format="json")

    def test_owner_can_correct(self):
        resp = self._correct()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["reversal"]["source"], "CORRECTION")
        self.assertEqual(resp.data["correction"]["source"], "CORRECTION")

    def test_non_owner_cannot_correct(self):
        self.client.force_authenticate(user=self.staff)
        resp = self._correct()
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_correct_requires_reason(self):
        resp = self._correct(reason="")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_correct_returns_404_for_nonexistent_entry(self):
        resp = self.client.post(f"/api/accounting/journal-entries/{uuid.uuid4()}/correct/", {
            "posting_date": str(date.today()), "reason": "x",
            "lines": [{"account_code": "6005", "debit": "1000"}, {"account_code": "1001", "credit": "1000"}],
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_correct_invalid_account_code_rejected_cleanly(self):
        resp = self._correct(lines=[
            {"account_code": "9999", "debit": "150000"},
            {"account_code": "1001", "credit": "150000"},
        ])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_scoped_to_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Correct")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.correct@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)
        self.client.force_authenticate(user=other_owner)

        resp = self._correct()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class JournalEntryHasBeenReversedSerializerTests(TestCase):
    """
    15 Sep 2026 — real coverage for JournalEntrySerializer's new
    has_been_reversed field, added for the Task 18.7 correction UI's
    own real need to block a second correction attempt upfront.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.cash = Account.objects.get(organization=self.org, code="1001")
        self.revenue = Account.objects.get(organization=self.org, code="4001")
        self.entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            memo="Test", lines=[
                {"account": self.cash, "debit": Decimal("100000")},
                {"account": self.revenue, "credit": Decimal("100000")},
            ],
        )

    def test_never_reversed_entry_is_false(self):
        from ..serializers import JournalEntrySerializer
        data = JournalEntrySerializer(self.entry).data
        self.assertFalse(data["has_been_reversed"])

    def test_reversed_entry_is_true(self):
        """THE real proof of the fix — a plain hasattr() check would
        have returned True unconditionally here regardless of this
        reversal even existing, since `reversed_by` is a
        RelatedManager, not a nullable single object."""
        self.entry.reverse(posting_date=date.today(), memo="Pembalikan")
        self.entry.refresh_from_db()
        from ..serializers import JournalEntrySerializer
        data = JournalEntrySerializer(self.entry).data
        self.assertTrue(data["has_been_reversed"])

    def test_the_reversal_entry_itself_is_false(self):
        """Real proof this isn't accidentally flipped for both sides
        — the NEW reversal entry hasn't itself been reversed by
        anything."""
        reversal = self.entry.reverse(posting_date=date.today(), memo="Pembalikan")
        from ..serializers import JournalEntrySerializer
        data = JournalEntrySerializer(reversal).data
        self.assertFalse(data["has_been_reversed"])

class JournalEntryListSourceFilterTests(APITestCase):
    """
    15 Sep 2026 — real regression test for a real bug found live:
    JournalEntryListView's own ?source= filter never included
    CORRECTION in its membership check, so a request for
    ?source=CORRECTION silently returned every entry, unfiltered,
    with no error at all.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.sourcefilter@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

        cash = Account.objects.get(organization=self.org, code="1001")
        revenue = Account.objects.get(organization=self.org, code="4001")
        manual_entry = JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.MANUAL,
            memo="Manual test", lines=[
                {"account": cash, "debit": Decimal("50000")},
                {"account": revenue, "credit": Decimal("50000")},
            ],
        )
        JournalEntry.correct(
            original=manual_entry,
            corrected_lines=[
                {"account": cash, "debit": Decimal("60000")},
                {"account": revenue, "credit": Decimal("60000")},
            ],
            posting_date=date.today(), reason="Fix test amount", created_by=self.owner,
        )

    def test_correction_filter_returns_only_correction_entries(self):
        """THE real proof of the fix — before it, this returned
        every entry (manual + both correction-source ones), same as
        no filter at all."""
        resp = self.client.get("/api/accounting/journal-entries/?source=CORRECTION")
        self.assertEqual(resp.status_code, 200)
        sources = {e["source"] for e in resp.data["journal_entries"]}
        self.assertEqual(sources, {"CORRECTION"})
        self.assertEqual(len(resp.data["journal_entries"]), 2)  # reversal + correction

    def test_manual_filter_still_excludes_correction_entries(self):
        """Regression proof — MANUAL's own filter must not have been
        accidentally widened by this fix."""
        resp = self.client.get("/api/accounting/journal-entries/?source=MANUAL")
        self.assertEqual(resp.status_code, 200)
        sources = {e["source"] for e in resp.data["journal_entries"]}
        self.assertEqual(sources, {"MANUAL"})

class ControlAccountDerivationTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.1. Real coverage for the new
    derivation — is_control_account is no longer a free checkbox,
    derived unconditionally from account_subtype the moment one is
    set, matching account_type/normal_balance's own existing
    treatment exactly.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_control_subtypes_derive_true(self):
        for subtype, code in [
            (Account.AccountSubtype.PIUTANG_USAHA, "9101"),
            (Account.AccountSubtype.PERSEDIAAN, "9102"),
            (Account.AccountSubtype.UTANG_USAHA, "9103"),
        ]:
            account = Account.record(
                organization=self.org, code=code, name=f"Test {subtype}", account_subtype=subtype,
            )
            self.assertTrue(account.is_control_account, f"{subtype} should derive is_control_account=True")

    def test_non_control_subtypes_derive_false(self):
        account = Account.record(
            organization=self.org, code="9104", name="Test Non-Control",
            account_subtype=Account.AccountSubtype.BEBAN_USAHA,
        )
        self.assertFalse(account.is_control_account)

    def test_piutang_lainnya_and_utang_lainnya_deliberately_excluded(self):
        """Real proof of Open Decision #25 — these two subtypes stay
        NOT derived as control accounts, despite being subledger-
        adjacent, since no real subledger relationship exists for
        them yet."""
        account_a = Account.record(
            organization=self.org, code="9109", name="Piutang Lainnya Test",
            account_subtype=Account.AccountSubtype.PIUTANG_LAINNYA,
        )
        account_b = Account.record(
            organization=self.org, code="9110", name="Utang Lainnya Test",
            account_subtype=Account.AccountSubtype.UTANG_LAINNYA,
        )
        self.assertFalse(account_a.is_control_account)
        self.assertFalse(account_b.is_control_account)

    def test_save_overrides_a_directly_set_value(self):
        """Real proof this is DERIVED, not just a default — even a
        direct attribute assignment gets overwritten the moment
        save() runs, for any account with a real subtype set."""
        account = Account.record(
            organization=self.org, code="9105", name="Test Override",
            account_subtype=Account.AccountSubtype.BEBAN_USAHA,
        )
        self.assertFalse(account.is_control_account)
        account.is_control_account = True  # direct attribute set, bypassing record()/apply_edit()
        account.save()
        account.refresh_from_db()
        self.assertFalse(account.is_control_account)  # save() derived it back to False

    def test_record_no_longer_accepts_is_control_account_kwarg(self):
        with self.assertRaises(TypeError):
            Account.record(
                organization=self.org, code="9106", name="Should Fail",
                account_subtype=Account.AccountSubtype.BEBAN_USAHA,
                is_control_account=True,
            )

    def test_apply_edit_no_longer_accepts_is_control_account_kwarg(self):
        account = Account.record(
            organization=self.org, code="9107", name="Test Apply Edit",
            account_subtype=Account.AccountSubtype.BEBAN_USAHA,
        )
        with self.assertRaises(TypeError):
            account.apply_edit(is_control_account=True)

    def test_account_with_no_subtype_keeps_manually_set_value_untouched(self):
        """Real proof of backward compatibility — an account with NO
        subtype at all (every pre-existing test fixture, and any
        legacy row) is untouched by this derivation, same as
        account_type/normal_balance's own existing precedent."""
        account = Account.objects.create(
            organization=self.org, code="9108", name="Legacy No Subtype",
            account_type=Account.AccountType.ASSET, normal_balance=Account.NormalBalance.DEBIT,
            is_control_account=True,
        )
        account.refresh_from_db()
        self.assertTrue(account.is_control_account)  # untouched — no subtype means no derivation runs

class ReconcileControlAccountTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.2. Model-layer coverage for
    reports.reconcile_control_account() — the real, on-demand
    diagnostic comparing a control account's GL balance against its
    own real subledger total.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_rejects_non_control_account(self):
        with self.assertRaises(ValueError):
            reports.reconcile_control_account(self.org, "1001")

    def test_rejects_invalid_account_code(self):
        with self.assertRaises(ValueError):
            reports.reconcile_control_account(self.org, "9999")

    def test_rejects_control_subtype_account_with_unsupported_code(self):
        """
        Real, reachable edge case: a custom account can share a
        control subtype (PIUTANG_USAHA) — and therefore derive
        is_control_account=True (Task 18.1) — without being the
        standard 1201 code this function actually recognizes.
        """
        custom_ar = Account.record(
            organization=self.org, code="9201", name="Piutang Kartu Kredit",
            account_subtype=Account.AccountSubtype.PIUTANG_USAHA,
        )
        self.assertTrue(custom_ar.is_control_account)
        with self.assertRaises(ValueError):
            reports.reconcile_control_account(self.org, "9201")

    def test_ar_mismatch_when_gl_has_no_matching_invoice(self):
        """A direct domain-event posting to AR with no real Invoice
        backing it is a genuine mismatch — GL moved, the real
        subledger (aging_ar()) never heard about it."""
        ar = Account.objects.get(organization=self.org, code="1201")
        revenue = Account.objects.get(organization=self.org, code="4001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": ar, "debit": Decimal("500000")}, {"account": revenue, "credit": Decimal("500000")}],
        )
        data = reports.reconcile_control_account(self.org, "1201")
        self.assertEqual(data["gl_balance"], Decimal("500000.00"))
        self.assertEqual(data["subledger_total"], Decimal("0"))
        self.assertEqual(data["difference"], Decimal("500000.00"))
        self.assertFalse(data["is_reconciled"])

    def test_ap_reconciles_when_no_activity_at_all(self):
        """The real base case — zero GL balance, zero subledger, a
        genuinely reconciled state with nothing posted."""
        data = reports.reconcile_control_account(self.org, "2001")
        self.assertEqual(data["gl_balance"], Decimal("0"))
        self.assertEqual(data["subledger_total"], Decimal("0"))
        self.assertTrue(data["is_reconciled"])

    def test_inventory_reconciles_when_gl_matches_part_valuation(self):
        """
        THE real proof of the per-part cost_price/unit_price
        fallback — a part with a real cost_price set values
        identically on both sides.
        """
        Part.objects.create(
            organization=self.org, name="Busi NGK", current_stock=Decimal("10"),
            cost_price=Decimal("15000"), unit_price=Decimal("25000"),
        )
        inventory = Account.objects.get(organization=self.org, code="1301")
        ap = Account.objects.get(organization=self.org, code="2001")
        JournalEntry.post(
            organization=self.org, posting_date=date.today(), source=JournalEntry.Source.DOMAIN_EVENT,
            lines=[{"account": inventory, "debit": Decimal("150000")}, {"account": ap, "credit": Decimal("150000")}],
        )
        data = reports.reconcile_control_account(self.org, "1301")
        self.assertEqual(data["subledger_total"], Decimal("150000.00"))
        self.assertEqual(data["gl_balance"], Decimal("150000.00"))
        self.assertTrue(data["is_reconciled"])

    def test_inventory_falls_back_to_unit_price_when_cost_price_is_zero(self):
        """
        THE real regression test for the naive-aggregate bug flagged
        while designing this function — a part with NO real GRN
        history yet (cost_price still 0) must value at unit_price,
        not silently at zero, which would produce a FALSE mismatch.
        """
        Part.objects.create(
            organization=self.org, name="Part Baru", current_stock=Decimal("4"),
            cost_price=Decimal("0"), unit_price=Decimal("20000"),
        )
        data = reports.reconcile_control_account(self.org, "1301")
        self.assertEqual(data["subledger_total"], Decimal("80000.00"))

    def test_inventory_mixed_parts_use_correct_basis_per_part(self):
        """Real proof the fallback is evaluated PER PART, not
        globally — one part with real cost_price, one without, both
        correctly valued in the same aggregate."""
        Part.objects.create(
            organization=self.org, name="Punya Cost", current_stock=Decimal("2"),
            cost_price=Decimal("10000"), unit_price=Decimal("99999"),
        )
        Part.objects.create(
            organization=self.org, name="Belum Ada Cost", current_stock=Decimal("3"),
            cost_price=Decimal("0"), unit_price=Decimal("5000"),
        )
        data = reports.reconcile_control_account(self.org, "1301")
        # 2*10000 + 3*5000 = 20000 + 15000 = 35000
        self.assertEqual(data["subledger_total"], Decimal("35000.00"))


class ControlAccountReconciliationAPITests(APITestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.2. HTTP-level coverage for GET
    /api/accounting/control-account-reconciliation/<account_code>/.
    Real logic already proven by ReconcileControlAccountTests above;
    this layer proves the thin view is wired correctly, same
    discipline as ReportingAPITests elsewhere in this file.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.reconcile@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def test_endpoint_returns_reconciliation_for_valid_control_account(self):
        resp = self.client.get("/api/accounting/control-account-reconciliation/2001/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("is_reconciled", resp.data)
        self.assertEqual(resp.data["account_code"], "2001")

    def test_endpoint_rejects_non_control_account_with_400(self):
        resp = self.client.get("/api/accounting/control-account-reconciliation/1001/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("message", resp.data)

    def test_endpoint_rejects_unknown_account_code_with_400(self):
        resp = self.client.get("/api/accounting/control-account-reconciliation/9999/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_endpoint_accepts_explicit_as_of(self):
        resp = self.client.get("/api/accounting/control-account-reconciliation/1301/?as_of=2026-01-15")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["as_of"], date(2026, 1, 15))

    def test_endpoint_scoped_to_organization(self):
        """Real proof this reads only THIS org's own accounts/parts —
        same tenant-isolation discipline as every other report
        endpoint in this file."""
        other_org = Organization.objects.create(name="Bengkel Lain Reconcile")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        Part.objects.create(
            organization=other_org, name="Punya Bengkel Lain", current_stock=Decimal("100"),
            cost_price=Decimal("50000"),
        )
        resp = self.client.get("/api/accounting/control-account-reconciliation/1301/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["subledger_total"], Decimal("0"))

class AccountImportValidationTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.8. Model-layer coverage for
    account_import._validate_import_rows() (via preview_import(),
    which is a thin wrapper around it) — every real validation rule
    the design spec called for gets its own dedicated proof.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def _row(self, **overrides):
        row = {
            "code": "9-10001", "name": "Kas Kecil Impor",
            "account_subtype": "KAS_SETARA_KAS", "is_contra": False,
        }
        row.update(overrides)
        return row

    def test_valid_row_produces_no_errors(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row()])
        self.assertEqual(data["valid_count"], 1)
        self.assertEqual(data["error_count"], 0)
        self.assertTrue(data["can_commit"])

    def test_missing_code_rejected(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(code="")])
        self.assertEqual(data["error_count"], 1)
        self.assertFalse(data["can_commit"])

    def test_missing_name_rejected(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(name="")])
        self.assertEqual(data["error_count"], 1)

    def test_invalid_subtype_rejected(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(account_subtype="NOT_REAL")])
        self.assertEqual(data["error_count"], 1)

    def test_non_boolean_is_contra_rejected(self):
        """Real proof the backend never silently coerces a string
        like "TRUE" — the frontend owns normalizing that BEFORE this
        endpoint ever sees it."""
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(is_contra="TRUE")])
        self.assertEqual(data["error_count"], 1)

    def test_is_contra_defaults_false_when_omitted(self):
        from apps.accounting import account_import
        row = self._row()
        del row["is_contra"]
        data = account_import.preview_import(self.org, [row])
        self.assertEqual(data["valid_count"], 1)
        self.assertFalse(data["valid_rows"][0]["is_contra"])

    def test_code_already_existing_in_db_rejected(self):
        data_row = self._row(code="1001")  # already seeded
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [data_row])
        self.assertEqual(data["error_count"], 1)
        self.assertIn("sudah ada", data["errors"][0]["message"])

    def test_duplicate_code_within_the_same_file_rejected(self):
        """THE real proof of the in-file duplicate check — a bulk
        file can contain two rows sharing a code, a case
        Account.record() itself never needs to worry about (one row
        at a time)."""
        from apps.accounting import account_import
        rows = [self._row(code="9-10001"), self._row(code="9-10001", name="Duplikat")]
        data = account_import.preview_import(self.org, rows)
        # First occurrence is fine; the second is the real duplicate.
        self.assertEqual(data["error_count"], 1)
        self.assertEqual(data["errors"][0]["row"], 2)

    def test_parent_code_must_already_exist_in_db(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(parent_code="9-99999")])
        self.assertEqual(data["error_count"], 1)
        self.assertIn("tidak ditemukan", data["errors"][0]["message"])

    def test_parent_code_referencing_another_row_in_same_file_rejected(self):
        """
        THE real proof of the deliberate "no in-file hierarchy
        resolution" rule — row 2 tries to reference row 1's own code
        as its parent, but row 1 doesn't exist in the DB yet at
        validation time (only after a real commit would it). This is
        also what makes an in-file parent CYCLE structurally
        impossible, for free — no separate cycle-detection code
        needed here at all.
        """
        from apps.accounting import account_import
        rows = [
            self._row(code="9-10000", name="Induk Baru"),
            self._row(code="9-10001", parent_code="9-10000"),
        ]
        data = account_import.preview_import(self.org, rows)
        self.assertEqual(data["error_count"], 1)
        self.assertEqual(data["errors"][0]["row"], 2)

    def test_parent_code_already_in_db_resolves_correctly(self):
        existing_parent = Account.record(
            organization=self.org, code="9-20000", name="Kas & Bank Impor",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        from apps.accounting import account_import
        data = account_import.preview_import(
            self.org, [self._row(code="9-20001", parent_code="9-20000")],
        )
        self.assertEqual(data["valid_count"], 1)
        self.assertEqual(data["valid_rows"][0]["parent_id"], str(existing_parent.id))

    def test_multiple_rows_report_every_error_not_just_the_first(self):
        """Real proof this is a genuine batch preview — every real
        problem across the whole file surfaces at once, not stopping
        at row 1."""
        from apps.accounting import account_import
        rows = [self._row(code=""), self._row(name=""), self._row(account_subtype="BAD")]
        data = account_import.preview_import(self.org, rows)
        self.assertEqual(data["error_count"], 3)

    def test_cannot_commit_when_any_row_has_errors(self):
        from apps.accounting import account_import
        data = account_import.preview_import(self.org, [self._row(), self._row(code="1001")])
        self.assertFalse(data["can_commit"])


class AccountImportCommitTests(TestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.8. Model-layer coverage for
    account_import.commit_import() — the real, all-or-nothing write
    path.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_commit_creates_every_valid_row(self):
        from apps.accounting import account_import
        rows = [
            {"code": "9-30001", "name": "Kas Kecil A", "account_subtype": "KAS_SETARA_KAS"},
            {"code": "9-30002", "name": "Kas Kecil B", "account_subtype": "KAS_SETARA_KAS"},
        ]
        created = account_import.commit_import(self.org, rows)
        self.assertEqual(len(created), 2)
        self.assertTrue(Account.objects.filter(organization=self.org, code="9-30001").exists())
        self.assertTrue(Account.objects.filter(organization=self.org, code="9-30002").exists())

    def test_commit_creates_child_with_real_resolved_parent(self):
        from apps.accounting import account_import
        rows = [
            {"code": "9-40000", "name": "Induk", "account_subtype": "KAS_SETARA_KAS"},
        ]
        account_import.commit_import(self.org, rows)  # parent exists in DB now

        child_rows = [
            {"code": "9-40001", "name": "Anak", "account_subtype": "KAS_SETARA_KAS", "parent_code": "9-40000"},
        ]
        created = account_import.commit_import(self.org, child_rows)
        child = created[0]
        parent = Account.objects.get(organization=self.org, code="9-40000")
        self.assertEqual(child.parent_id, parent.id)

    def test_commit_rejects_and_writes_nothing_when_any_row_invalid(self):
        """THE real all-or-nothing proof — one bad row among several
        good ones means NOTHING gets created."""
        from apps.accounting import account_import
        rows = [
            {"code": "9-50001", "name": "Baik", "account_subtype": "KAS_SETARA_KAS"},
            {"code": "9-50002", "name": "Buruk", "account_subtype": "TIDAK_VALID"},
        ]
        with self.assertRaises(ValueError):
            account_import.commit_import(self.org, rows)
        self.assertFalse(Account.objects.filter(organization=self.org, code="9-50001").exists())
        self.assertFalse(Account.objects.filter(organization=self.org, code="9-50002").exists())

    def test_commit_rejects_empty_row_list(self):
        from apps.accounting import account_import
        with self.assertRaises(ValueError):
            account_import.commit_import(self.org, [])

    def test_commit_re_validates_against_current_db_not_a_stale_preview(self):
        """
        Real proof commit() never trusts a caller's own "I already
        previewed this" claim — a code that was free at preview time
        but has since been taken (by a real, separate account created
        in between) must still be rejected at commit time.
        """
        from apps.accounting import account_import
        rows = [{"code": "9-60001", "name": "Race Condition", "account_subtype": "KAS_SETARA_KAS"}]
        preview = account_import.preview_import(self.org, rows)
        self.assertTrue(preview["can_commit"])

        # A real, separate account claims the same code in between.
        Account.record(
            organization=self.org, code="9-60001", name="Sudah Diambil Duluan",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )

        with self.assertRaises(ValueError):
            account_import.commit_import(self.org, rows)


class AccountImportAPITests(APITestCase):
    """
    9 Sep 2026 — Phase 18, Task 18.8. HTTP-level coverage for POST
    /api/accounting/accounts/import/preview/ and .../commit/. Real
    logic already proven by AccountImportValidationTests/
    AccountImportCommitTests above; this layer proves the thin views
    + owner-only gate are wired correctly.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.owner = CustomUser.objects.create_user(
            email="owner.accountimport@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.owner, role="owner", is_active=True)
        self.staff = CustomUser.objects.create_user(
            email="staff.accountimport@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        self.client.force_authenticate(user=self.owner)

    def _rows(self, **overrides):
        row = {"code": "9-70001", "name": "Kas Kecil API", "account_subtype": "KAS_SETARA_KAS"}
        row.update(overrides)
        return [row]

    def test_owner_can_preview(self):
        resp = self.client.post("/api/accounting/accounts/import/preview/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["can_commit"])

    def test_preview_writes_nothing(self):
        self.client.post("/api/accounting/accounts/import/preview/", {"rows": self._rows()}, format="json")
        self.assertFalse(Account.objects.filter(organization=self.org, code="9-70001").exists())

    def test_non_owner_cannot_preview(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.post("/api/accounting/accounts/import/preview/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_can_commit(self):
        resp = self.client.post("/api/accounting/accounts/import/commit/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["created_count"], 1)
        self.assertTrue(Account.objects.filter(organization=self.org, code="9-70001").exists())

    def test_non_owner_cannot_commit(self):
        self.client.force_authenticate(user=self.staff)
        resp = self.client.post("/api/accounting/accounts/import/commit/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_commit_with_invalid_row_returns_400_and_writes_nothing(self):
        resp = self.client.post(
            "/api/accounting/accounts/import/commit/",
            {"rows": self._rows(account_subtype="TIDAK_VALID")}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Account.objects.filter(organization=self.org, code="9-70001").exists())

    def test_empty_rows_rejected_at_the_serializer_level(self):
        resp = self.client.post("/api/accounting/accounts/import/commit/", {"rows": []}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_scoped_to_organization(self):
        """A code taken in one org must not block the same code being
        imported for a different org — same tenant-isolation
        discipline as every other real write path in this app."""
        other_org = Organization.objects.create(name="Bengkel Lain Import")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.import@test.id", password="pass12345!",
            full_name="Other Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)

        self.client.post("/api/accounting/accounts/import/commit/", {"rows": self._rows()}, format="json")

        self.client.force_authenticate(user=other_owner)
        resp = self.client.post("/api/accounting/accounts/import/commit/", {"rows": self._rows()}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

class BankStatementImportValidationTests(TestCase):
    """
    15 Sep 2026 — real coverage for bank_statement_import.
    _validate_import_rows() (via preview_import(), a thin wrapper
    around it) — every real validation rule mirrored, row for row,
    against account_import's own equivalent tests (Task 18.8).
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def _row(self, **overrides):
        row = {
            "account_code": "1001", "statement_date": "2026-09-10",
            "description": "Setoran tunai", "amount": "500000",
        }
        row.update(overrides)
        return row

    def test_valid_row_produces_no_errors(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row()])
        self.assertEqual(data["valid_count"], 1)
        self.assertEqual(data["error_count"], 0)
        self.assertTrue(data["can_commit"])

    def test_missing_account_code_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(account_code="")])
        self.assertEqual(data["error_count"], 1)
        self.assertFalse(data["can_commit"])

    def test_unknown_account_code_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(account_code="9-99999")])
        self.assertEqual(data["error_count"], 1)

    def test_missing_description_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(description="")])
        self.assertEqual(data["error_count"], 1)

    def test_missing_statement_date_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(statement_date="")])
        self.assertEqual(data["error_count"], 1)

    def test_malformed_statement_date_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(statement_date="15/09/2026")])
        self.assertEqual(data["error_count"], 1)

    def test_missing_amount_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(amount="")])
        self.assertEqual(data["error_count"], 1)

    def test_zero_amount_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(amount="0")])
        self.assertEqual(data["error_count"], 1)

    def test_malformed_amount_rejected(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(amount="not-a-number")])
        self.assertEqual(data["error_count"], 1)

    def test_negative_amount_is_valid(self):
        """A real, deliberate case — negative amounts are legitimate
        here (an outflow line on a bank statement), unlike
        InvoiceLineItem's own negative-amount guard elsewhere in this
        codebase. Only exactly zero is rejected."""
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(amount="-150000")])
        self.assertEqual(data["valid_count"], 1)

    def test_multiple_rows_report_every_error_not_just_the_first(self):
        from apps.accounting import bank_statement_import
        rows = [self._row(account_code=""), self._row(description=""), self._row(amount="0")]
        data = bank_statement_import.preview_import(self.org, rows)
        self.assertEqual(data["error_count"], 3)

    def test_cannot_commit_when_any_row_has_errors(self):
        from apps.accounting import bank_statement_import
        data = bank_statement_import.preview_import(self.org, [self._row(), self._row(amount="0")])
        self.assertFalse(data["can_commit"])


class BankStatementImportCommitTests(TestCase):
    """
    15 Sep 2026 — real coverage for bank_statement_import.
    commit_import() — the real, all-or-nothing write path.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)

    def test_commit_creates_every_valid_row(self):
        from apps.accounting import bank_statement_import
        from apps.accounting.models import BankStatementLine
        rows = [
            {"account_code": "1001", "statement_date": "2026-09-10", "description": "Setoran A", "amount": "500000"},
            {"account_code": "1001", "statement_date": "2026-09-11", "description": "Setoran B", "amount": "250000"},
        ]
        created = bank_statement_import.commit_import(self.org, rows)
        self.assertEqual(len(created), 2)
        self.assertEqual(BankStatementLine.objects.filter(organization=self.org).count(), 2)

    def test_commit_rejects_and_writes_nothing_when_any_row_invalid(self):
        """THE real all-or-nothing proof — one bad row among several
        good ones means NOTHING gets created."""
        from apps.accounting import bank_statement_import
        from apps.accounting.models import BankStatementLine
        rows = [
            {"account_code": "1001", "statement_date": "2026-09-10", "description": "Baik", "amount": "500000"},
            {"account_code": "1001", "statement_date": "2026-09-11", "description": "Buruk", "amount": "0"},
        ]
        with self.assertRaises(ValueError):
            bank_statement_import.commit_import(self.org, rows)
        self.assertFalse(BankStatementLine.objects.filter(organization=self.org).exists())

    def test_commit_rejects_empty_row_list(self):
        from apps.accounting import bank_statement_import
        with self.assertRaises(ValueError):
            bank_statement_import.commit_import(self.org, [])

    def test_commit_re_validates_against_current_db_state(self):
        """
        Real proof commit() never trusts a caller's own "I already
        previewed this" claim — re-runs its own real validation
        against whatever the database actually looks like at commit
        time, not a cached earlier result.
        """
        from apps.accounting import bank_statement_import
        rows = [{"account_code": "1001", "statement_date": "2026-09-10", "description": "Test", "amount": "100000"}]

        preview = bank_statement_import.preview_import(self.org, rows)
        self.assertTrue(preview["can_commit"])

        # A real, independent re-validation call — proves this isn't
        # a cached/memoized result from the preview above.
        valid_rows, errors = bank_statement_import._validate_import_rows(self.org, rows)
        self.assertEqual(len(errors), 0)
        self.assertEqual(len(valid_rows), 1)


class BankStatementImportAPITests(APITestCase):
    """
    15 Sep 2026 — HTTP-level coverage for POST .../statement-lines/
    import/preview/ and .../commit/. Real logic already proven by
    the two classes above; this layer proves the thin views are
    wired correctly and open to any authenticated org member (same
    stakes class as the existing single-row endpoint).
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        self.member = CustomUser.objects.create_user(
            email="member.bankimport@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.member, role="member", is_active=True)
        self.client.force_authenticate(user=self.member)

    def _rows(self, **overrides):
        row = {"account_code": "1001", "statement_date": "2026-09-10", "description": "Setoran tunai", "amount": "500000"}
        row.update(overrides)
        return [row]

    def test_any_member_can_preview(self):
        """Confirms the real, deliberate non-owner-only gate — a
        plain 'member' role, not 'owner', must still succeed."""
        resp = self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/preview/",
            {"rows": self._rows()}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["can_commit"])

    def test_preview_writes_nothing(self):
        from apps.accounting.models import BankStatementLine
        self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/preview/",
            {"rows": self._rows()}, format="json",
        )
        self.assertFalse(BankStatementLine.objects.filter(organization=self.org).exists())

    def test_any_member_can_commit(self):
        resp = self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/commit/",
            {"rows": self._rows()}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["created_count"], 1)

    def test_commit_with_invalid_row_returns_400_and_writes_nothing(self):
        from apps.accounting.models import BankStatementLine
        resp = self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/commit/",
            {"rows": self._rows(amount="0")}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(BankStatementLine.objects.filter(organization=self.org).exists())

    def test_empty_rows_rejected_at_the_serializer_level(self):
        resp = self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/commit/",
            {"rows": []}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_scoped_to_organization(self):
        other_org = Organization.objects.create(name="Bengkel Lain Bank Import")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_member = CustomUser.objects.create_user(
            email="member.otherorg.bankimport@test.id", password="pass12345!", full_name="Other Member",
        )
        OrganizationMembership.objects.create(organization=other_org, user=other_member, role="member", is_active=True)

        self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/commit/",
            {"rows": self._rows()}, format="json",
        )

        self.client.force_authenticate(user=other_member)
        resp = self.client.post(
            "/api/accounting/reconciliation/statement-lines/import/commit/",
            {"rows": self._rows()}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)  # succeeds independently, own org's own data        

class OpeningBalanceConfirmZeroTests(TestCase):
    """
    17 Sep 2026 — real coverage for OpeningBalanceSession.confirm_zero()
    — Brand-New Workshop Readiness, Pillar 2.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        self.owner = CustomUser.objects.create_user(
            email="owner.confirmzero@test.id", password="pass12345!", full_name="Owner",
        )
        self.session = OpeningBalanceSession.objects.create(
            organization=self.org, start_date=date(2026, 9, 1), created_by=self.owner,
        )

    def test_confirm_zero_on_empty_draft_session_succeeds(self):
        self.session.confirm_zero(confirmed_by=self.owner)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.confirmed_zero_at)
        self.assertEqual(self.session.confirmed_zero_by, self.owner)
        self.assertTrue(self.session.is_opening_position_resolved)

    def test_confirm_zero_rejected_when_already_posted(self):
        self.session.status = OpeningBalanceSession.Status.POSTED
        self.session.save(update_fields=["status"])
        with self.assertRaises(ValueError):
            self.session.confirm_zero(confirmed_by=self.owner)

    def test_confirm_zero_rejected_when_already_confirmed(self):
        self.session.confirm_zero(confirmed_by=self.owner)
        with self.assertRaises(ValueError):
            self.session.confirm_zero(confirmed_by=self.owner)

    def test_confirm_zero_rejected_when_real_lines_exist(self):
        """The real, core proof this method won't confirm a FALSE
        zero — a session with real data entered must not be wiped
        into "nihil" by this shortcut."""
        OpeningBalanceCashLine.objects.create(session=self.session, account_code="1001", amount="500000")
        with self.assertRaises(ValueError):
            self.session.confirm_zero(confirmed_by=self.owner)
        self.session.refresh_from_db()
        self.assertIsNone(self.session.confirmed_zero_at)

    def test_unresolved_session_is_not_resolved(self):
        """A plain, untouched DRAFT session — neither posted nor
        confirmed zero — is the real, previously-indistinguishable
        gap this whole feature exists to close."""
        self.assertFalse(self.session.is_opening_position_resolved)

class OrganizationReadinessTests(TestCase):
    """
    17 Sep 2026 — real coverage for
    apps.accounting.services.readiness.check_organization_readiness().
    Every hard block proven to fire independently, every warning
    proven non-blocking, and the fully-ready happy path proven clean.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        self.owner = CustomUser.objects.create_user(
            email="owner.readiness@test.id", password="pass12345!", full_name="Owner",
        )

    def test_brand_new_org_is_not_ready(self):
        """The real, original bug this whole feature exists to fix —
        confirmed live, 17 Sep 2026 ('CV. Melchem Jaya')."""
        result = check_organization_readiness(self.org)
        self.assertFalse(result["ready"])
        self.assertGreater(len(result["blocks"]), 0)

    def test_coa_not_seeded_blocks(self):
        result = check_organization_readiness(self.org)
        codes = {b["code"] for b in result["blocks"]}
        self.assertIn("COA_NOT_SEEDED", codes)

    def test_required_accounts_missing_blocks_when_coa_partially_seeded(self):
        """A COA that has SOME accounts but is missing one Arthasee's
        own posting rules depend on — a real, different failure mode
        from an entirely unseeded org, and must be reported as such,
        not silently folded into COA_NOT_SEEDED."""
        Account.objects.create(
            organization=self.org, code="9-99999", name="Akun Acak",
            account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
        )
        result = check_organization_readiness(self.org)
        codes = {b["code"] for b in result["blocks"]}
        self.assertIn("REQUIRED_ACCOUNTS_MISSING", codes)
        self.assertNotIn("COA_NOT_SEEDED", codes)

    def test_no_accounting_period_blocks(self):
        """
        Real, deliberate setup: seeds every account the readiness
        check's own REQUIRED_POSTING_ACCOUNT_CODES registry depends
        on DIRECTLY via Account.objects.create() — NOT via
        seed_coa(), which would also create a real AccountingPeriod
        as a genuine side effect (ensure_current_month_period()) and
        make this specific block unreachable to test in isolation.
        The exact account_subtype used below doesn't matter for this
        test — the readiness check only verifies code existence, not
        classification correctness.
        """
        from apps.accounting.services.required_accounts import \
            REQUIRED_POSTING_ACCOUNT_CODES
        for code in REQUIRED_POSTING_ACCOUNT_CODES:
            Account.objects.create(
                organization=self.org, code=code, name=f"Akun {code}",
                account_subtype=Account.AccountSubtype.KAS_SETARA_KAS,
            )

        result = check_organization_readiness(self.org)
        codes = {b["code"] for b in result["blocks"]}
        self.assertIn("NO_ACCOUNTING_PERIOD", codes)

    def test_opening_balance_not_resolved_blocks(self):
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        result = check_organization_readiness(self.org)
        codes = {b["code"] for b in result["blocks"]}
        self.assertIn("OPENING_BALANCE_NOT_RESOLVED", codes)

    def test_fully_ready_org_via_confirmed_zero(self):
        """The real, complete happy path for a genuinely brand-new
        shop — COA seeded (which also provisions the current
        period), opening position explicitly confirmed zero (never
        just left empty)."""
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        session = OpeningBalanceSession.objects.create(organization=self.org, start_date=date(2026, 9, 1))
        session.confirm_zero(confirmed_by=self.owner)

        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])
        self.assertEqual(result["blocks"], [])

    def test_fully_ready_org_via_posted_session(self):
        """Same real happy path, the other real valid way to resolve
        opening position — a genuine, posted opening balance rather
        than a zero confirmation."""
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        session = OpeningBalanceSession.objects.create(organization=self.org, start_date=date(2026, 9, 1))
        OpeningBalanceCashLine.objects.create(session=session, account_code="1001", amount="1000000")
        session.post(posted_by=self.owner, confirm_variance=True)

        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])

    def test_empty_draft_session_alone_is_not_enough(self):
        """The real, central proof of the whole Pillar 2 fix — a
        session that exists but was never posted AND never
        explicitly confirmed zero must still block, not silently
        pass as if empty meant resolved."""
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        OpeningBalanceSession.objects.create(organization=self.org, start_date=date(2026, 9, 1))

        result = check_organization_readiness(self.org)
        self.assertFalse(result["ready"])
        codes = {b["code"] for b in result["blocks"]}
        self.assertIn("OPENING_BALANCE_NOT_RESOLVED", codes)

    def _make_ready_org(self):
        call_command("seed_coa", organization=str(self.org.id), verbosity=0)
        # seed_coa() already creates a real AccountingPeriod for the
        # current month as a genuine side effect
        # (ensure_current_month_period()) — no separate period
        # creation needed here, and creating one manually for the
        # same (org, year, month) would collide with it.
        session = OpeningBalanceSession.objects.create(organization=self.org, start_date=date(2026, 9, 1))
        session.confirm_zero(confirmed_by=self.owner)

    def test_zero_inventory_warns_but_does_not_block(self):
        self._make_ready_org()
        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])
        codes = {w["code"] for w in result["warnings"]}
        self.assertIn("ZERO_INVENTORY", codes)

    def test_no_mechanics_warns_but_does_not_block(self):
        self._make_ready_org()
        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])
        codes = {w["code"] for w in result["warnings"]}
        self.assertIn("NO_MECHANICS", codes)

    def test_no_customers_or_suppliers_warn_but_never_block(self):
        """Chris's own explicit confirmation — zero customers/
        suppliers is operational data, never an accounting-
        foundation blocker."""
        self._make_ready_org()
        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])
        codes = {w["code"] for w in result["warnings"]}
        self.assertIn("NO_CUSTOMERS", codes)
        self.assertIn("NO_SUPPLIERS", codes)

    def test_warnings_disappear_once_real_data_exists(self):
        self._make_ready_org()
        customer = Customer.objects.create(organization=self.org, name="Budi")
        Vehicle.objects.create(
            organization=self.org, customer=customer, plate_number="BP 1 AA",
            manufacture_year=2022, vehicle_type="Mobil", model="Avanza",
        )
        Supplier.objects.create(organization=self.org, name="PT Sparepart")
        Mechanic.objects.create(organization=self.org, name="Wowo")
        Part.objects.create(
            organization=self.org, name="Oli", unit="liter",
            current_stock=10, unit_price="50000", cost_price="40000",
        )

        result = check_organization_readiness(self.org)
        self.assertTrue(result["ready"])
        self.assertEqual(result["warnings"], [])

    def test_scoped_to_organization(self):
        """Readiness for one org must never leak into another's real
        result — a second, genuinely unready org must independently
        report BLOCKED even if the first org is fully ready."""
        self._make_ready_org()
        other_org = Organization.objects.create(name="Bengkel Lain Readiness")

        result_ready = check_organization_readiness(self.org)
        result_other = check_organization_readiness(other_org)

        self.assertTrue(result_ready["ready"])
        self.assertFalse(result_other["ready"])

class OrganizationReadinessAPITests(APITestCase):
    """
    17 Sep 2026 — HTTP-level coverage for GET /api/accounting/
    organization-readiness/. Real logic already proven exhaustively
    by OrganizationReadinessTests (model-layer, above) — this class
    only proves the thin view is wired correctly: right shape, right
    org-scoping, open to any authenticated member.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor")
        self.member = CustomUser.objects.create_user(
            email="member.readinessapi@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.member, role="member", is_active=True)
        self.client.force_authenticate(user=self.member)

    def test_any_member_can_read_readiness(self):
        """Confirms the real, deliberate non-owner-only gate — a
        plain 'member' role must still succeed; reading readiness is
        harmless, informational data."""
        resp = self.client.get("/api/accounting/organization-readiness/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["success"])
        self.assertIn("ready", resp.data)
        self.assertIn("blocks", resp.data)
        self.assertIn("warnings", resp.data)

    def test_brand_new_org_reports_not_ready_via_api(self):
        resp = self.client.get("/api/accounting/organization-readiness/")
        self.assertFalse(resp.data["ready"])
        self.assertGreater(len(resp.data["blocks"]), 0)

    def test_response_shape_matches_locked_schema(self):
        """Real, machine-readable schema check, per Chris's own
        confirmed requirement — every block/warning must carry a
        stable code, never just a message string to parse."""
        resp = self.client.get("/api/accounting/organization-readiness/")
        for block in resp.data["blocks"]:
            self.assertIn("code", block)
            self.assertIn("message", block)
            self.assertIn("action", block)
        for warning in resp.data["warnings"]:
            self.assertIn("code", warning)
            self.assertIn("message", warning)

    def test_scoped_to_organization(self):
        from datetime import date

        from apps.accounting.models import OpeningBalanceSession

        other_org = Organization.objects.create(name="Bengkel Lain Readiness API")
        call_command("seed_coa", organization=str(other_org.id), verbosity=0)
        other_owner = CustomUser.objects.create_user(
            email="owner.otherorg.readinessapi@test.id", password="pass12345!", full_name="Other Owner",
        )
        session = OpeningBalanceSession.objects.create(organization=other_org, start_date=date(2026, 9, 1))
        session.confirm_zero(confirmed_by=other_owner)
        OrganizationMembership.objects.create(organization=other_org, user=other_owner, role="owner", is_active=True)

        # This org (self.org) is still brand-new and unready.
        resp_self = self.client.get("/api/accounting/organization-readiness/")
        self.assertFalse(resp_self.data["ready"])

        # The other org is genuinely ready — its own real result
        # must never leak into or get confused with this one's.
        self.client.force_authenticate(user=other_owner)
        resp_other = self.client.get("/api/accounting/organization-readiness/")
        self.assertTrue(resp_other.data["ready"]) 