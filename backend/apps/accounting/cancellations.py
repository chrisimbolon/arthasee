# =============================================================================
# === backend/apps/accounting/cancellations.py ===
# =============================================================================
"""
Arthasee — Reversal & Cancellation Posting (Task 2.3)

Genuinely different concern from posting_engine.py / journal_generator.py
— those post NEW economic facts from domain events, using zero ORM
queries by design (see posting_engine.py's own module docstring).
This file reverses a PREVIOUSLY posted fact when a billing document
gets cancelled or refunded, which fundamentally REQUIRES a database
lookup — the original JournalEntry has to actually be found before
anything can be reversed.

Two reversal shapes, not one — reverse_for_event() (Half A, unpaid
cancellation) and reverse_for_refund_event() (Half B, paid refund)
are deliberately separate functions, not a shared "reverse whatever
you find" helper. By the time an invoice reaches PAID, Accounts
Receivable is already correctly at zero (cleared by the
PaymentReceived postings that got it there) — Half A's generic
line-flip would re-credit AR and push it negative if applied to a
paid invoice's original entry. Half B touches only the revenue lines
and credits Cash/Bank instead. Same underlying JournalEntry.post()
write path, genuinely different accounting logic above it.

6 Sep 2026 — both functions now thread a real actor into their own
reversing JournalEntry's created_by, closing a real audit-trail gap
found via a design-review trace (Sansan's own "who performed this
reversal" question, Q57), not a live incident: neither reversal ever
had a real user attached before, since neither event carried one.
InvoiceCancelled.cancelled_by/InvoiceRefunded.refunded_by are both
nullable UUIDs, not real model instances — resolved here via a soft
.filter().first() lookup, same "a since-deleted user must never
crash this" discipline every other created_by/received_by field in
this codebase already follows (all SET_NULL, all optional).
"""
from decimal import Decimal

from apps.accounting.models import Account, AccountRoleMapping, JournalEntry
from apps.accounting.periods import safe_local_date
from apps.accounting.posting_engine import cash_or_bank_account_code
from apps.organizations.models import Organization


def _resolve_actor(user_id):
    """
    Shared helper for both reversal functions below — a real user
    instance if user_id is set and still exists, None otherwise.
    Never raises: a since-deleted user is a real, anticipated state
    (every actor FK in this codebase is SET_NULL), not an error
    condition worth crashing a reversal over.
    """
    if user_id is None:
        return None
    from apps.authentication.models import CustomUser
    return CustomUser.objects.filter(pk=user_id).first()

def reverse_for_event(event) -> JournalEntry | None:
    """
    Task 2.3, Half A — unpaid invoice cancellation. Returns the
    reversing JournalEntry, or None if there was nothing to reverse:
      - event.issued_event_id is None — a legacy invoice issued
        before that field existed, or one whose original
        InvoiceIssued never actually posted (e.g. the Chart of
        Accounts wasn't seeded yet when it tried).
      - No JournalEntry exists with that reference_event_id — same
        "original posting never really happened" case, found instead
        of assumed.
      - This cancellation was already reversed before (idempotency
        guard, checked first, before any lookup work happens).

    9 Sep 2026 — Phase 18, Task 18.3. Real, deliberate simplification:
    this function's own job is now ONLY resolving which original
    entry needs reversing — the actual flip-and-post logic lives
    once, on JournalEntry.reverse() itself (models.py), not
    duplicated here. organization is no longer looked up separately
    either — original.reverse() already uses original.organization
    directly, which is always the same real tenant this event
    belongs to.
    """
    if JournalEntry.objects.filter(reference_event_id=event.event_id).exists():
        return None

    if event.issued_event_id is None:
        return None

    original = JournalEntry.objects.filter(reference_event_id=event.issued_event_id).first()
    if original is None:
        return None

    return original.reverse(
        posting_date=safe_local_date(event.occurred_at),
        memo=f"Reversal of {original.entry_number} — invoice cancelled",
        created_by=_resolve_actor(getattr(event, "cancelled_by", None)),
        event_type=event.event_type,
        reference_event_id=event.event_id,
    )


def reverse_for_refund_event(event) -> JournalEntry | None:
    """
    Task 2.3, Half B — paid invoice refund. Bespoke, NOT a reuse of
    reverse_for_event()'s generic flip — see this module's own
    docstring for exactly why. Touches only the revenue lines of the
    original InvoiceIssued posting, crediting Cash(1001) or
    Bank(1101) based on the refund's own method (independent of
    whatever method the original payment used).

    Same three no-op cases as reverse_for_event(): already reversed,
    issued_event_id is None, or no original entry found.
    """
    if JournalEntry.objects.filter(reference_event_id=event.event_id).exists():
        return None

    if event.issued_event_id is None:
        return None

    original = JournalEntry.objects.filter(reference_event_id=event.issued_event_id).first()
    if original is None:
        return None

    organization = Organization.objects.get(id=event.organization_id)

    # Every credit line on an InvoiceIssued-sourced entry IS a
    # revenue line, by construction — posting_engine.resolve()'s own
    # InvoiceIssued rule always shapes it Dr AR (debit) / Cr Service
    # + Cr Parts Revenue (credits). Filtering for credits here
    # naturally excludes the AR debit line without hardcoding
    # 4001/4002 and risking drift from what was really posted.
    revenue_lines = [line for line in original.lines.all() if line.credit_amount > 0]
    total_revenue = sum((line.credit_amount for line in revenue_lines), Decimal("0"))

    if total_revenue <= Decimal("0"):
        # Structurally shouldn't happen — an InvoiceIssued entry
        # always has at least one revenue credit line, since
        # JournalEntry.post() itself refuses a zero-total posting —
        # checked anyway rather than silently posting nothing for a
        # real refund.
        return None

    # 6 Oct 2026, Fix 2 — real bug found via Chris's own full test run:
    # this call site was never touched by the original Account Role
    # Mapping patch, despite cash_or_bank_account_code()'s own docstring
    # (posting_engine.py) explicitly naming this function as a real
    # caller — a genuine miss in the original audit. That function now
    # returns an AccountRole (AccountRole.CASH/BANK), not a literal code,
    # so its result has to go through AccountRoleMapping.resolve() too,
    # same as every other caller — no isinstance() guard needed here,
    # since this call site's input is always an AccountRole now, never a
    # dynamic literal.
    lines = [
        {"account": line.account, "debit": line.credit_amount, "credit": None}
        for line in revenue_lines
    ] + [
        {
            "account": Account.resolve(
                organization,
                AccountRoleMapping.resolve(organization, cash_or_bank_account_code(event.method)),
            ),
            "debit": None,
            "credit": total_revenue,
        },
    ]

    return JournalEntry.post(
        organization=organization,
        posting_date=event.transaction_date or safe_local_date(event.occurred_at),
        source=JournalEntry.Source.DOMAIN_EVENT,
        event_type=event.event_type,
        reference_event_id=event.event_id,
        memo=f"Refund of {original.entry_number} — invoice refunded",
        # 6 Sep 2026 — real audit-trail fix. See module docstring —
        # event.refunded_by is now genuinely populated, threaded all
        # the way from Refund.record()'s own real refunded_by
        # parameter.
        created_by=_resolve_actor(getattr(event, "refunded_by", None)),
        lines=lines,
    )
