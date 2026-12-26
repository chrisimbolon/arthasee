# =============================================================================
# === backend/apps/payments/models.py ===
# =============================================================================
"""
Arthasee — Payments

Three real write paths: Payment.record() (money in from customers),
Refund.record() (money back to customers), and SupplierPayment.record()
(money out to suppliers — Sprint 3, Task 3.3). All three mirror
JournalEntry.post() / WorkOrder.close()'s own shape: each owns its
own transaction.atomic(), validates before writing anything, and each
is the ONLY place its respective status transition happens anywhere
in the system.

SupplierPayment lives here, not in apps.purchasing, per the Roadmap's
own posting matrix — it lists SupplierPaymentMade under the payments
domain, not purchasing. Reuses Payment.METHOD_CHOICES directly, same
as Refund already does.

1 Sep 2026 — OperatingExpenseSequence/OperatingExpense (27 Aug) is
joined by InternalCashMutationSequence/InternalCashMutation: a real
internal cash movement (till -> bank, or bank -> till), Made's own
confirmed request while designing the Kas Harian dashboard. Mirrors
OperatingExpense's own skeleton exactly — same numbered-document
pattern, same "one classmethod is the only real entry point"
discipline.

2 Sep 2026 — Payment.record()/SupplierPayment.record()/
OperatingExpense.record() now thread a real display name
(customer_name/supplier_name/account_name) into their own published
event — real UX gap found on the Kas Harian dashboard: every memo
across the whole posting matrix was built from a raw ID, meaningless
in a friendly, owner-facing view. No new queries — each name was
already reachable off data already in hand at the point of
publishing.
"""
import uuid
from decimal import Decimal

from apps.core.models import TenantScopedModel
from django.db import models, transaction
from django.utils import timezone


class Payment(TenantScopedModel):
    """
    One real payment received against one Invoice. Multiple rows per
    Invoice are expected and normal, not an edge case — a deposit at
    intake followed by a balance payment at pickup is a genuinely
    common two-payment pattern in a real workshop.
    """
    METHOD_CHOICES = [
        ("cash",          "Tunai"),
        ("bank_transfer", "Transfer Bank"),
        ("qris",           "QRIS"),
        ("card",            "Kartu Debit/Kredit"),
        ("other",           "Lainnya"),
    ]

    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invoice = models.ForeignKey(
        "invoicing.Invoice", on_delete=models.PROTECT, related_name="payments",
        verbose_name="Invoice",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    method = models.CharField(
        max_length=20, choices=METHOD_CHOICES, default="cash", verbose_name="Metode",
    )
    received_at = models.DateTimeField(verbose_name="Waktu Diterima")
    reference = models.CharField(
        max_length=100, blank=True, verbose_name="Referensi",
        help_text="Nomor transfer, ID transaksi QRIS, dll — opsional.",
    )
    notes = models.TextField(blank=True, verbose_name="Catatan")
    # 10 Oct 2026 — PPh 23 + PPh Final UMKM patch, follow-up: was
    # previously validated and frozen into the posted journal line +
    # the PaymentReceived event payload (for the suggested-amount
    # calc) but never actually stored on the Payment row itself — a
    # real, flagged gap: it never showed up anywhere a human could
    # see it again (payment history, a printed receipt), only in the
    # GL. Pak Holan's own real ask, confirmed via WhatsApp: a
    # customer's finance team needs to be able to look at the record
    # of a payment and see the withheld amount called out, to
    # reconcile against the physical Bukti Potong they hold. Default
    # 0, not null — "not withheld" and "withheld nothing" are the
    # same real fact, no reason for a nullable tri-state here (same
    # discipline amount/deposit_amount elsewhere already follow).
    pph23_withheld_amount = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0"),
        verbose_name="PPh 23 Dipotong",
        help_text="Diisi hanya jika pelanggan institusi memotong PPh 23 langsung saat pembayaran ini.",
    )
    received_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Diterima Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Payment"
        verbose_name_plural  = "Payments"
        ordering             = ["received_at"]

    def __str__(self):
        return f"{self.invoice.number} — {self.amount} ({self.get_method_display()})"

    def _resolve_organization(self):
        return self.invoice.organization

    @classmethod
    def record(
        cls, *, invoice, amount, method="cash", received_at=None,
        reference="", notes="", received_by=None,
        pph23_withheld_amount=None,
    ):
        """
        The one real entry point for recording a payment — never
        construct Payment directly.

        Auto-transitions Invoice.status to "PAID" the moment
        balance_due actually reaches zero after this payment is
        recorded — re-derived from the DB-backed aggregate, not by
        trusting arithmetic on the in-memory `amount` argument alone.

        6 Sep 2026 — real, hard concurrency guard added (Sansan's own
        "double-payment race" question, Q50), not a live incident:
        the OLD version read invoice.status/invoice.balance_due
        BEFORE ever entering transaction.atomic(), against whatever
        was already loaded into memory — no row lock at all. Two
        near-simultaneous payment requests for the same invoice (a
        genuine double-click, or a frontend retry after a network
        timeout) could both read the same pre-payment balance_due,
        both pass validation, and both create a full, real Payment
        row — a genuine double payment, silently reducing AR twice
        for money that only came in once.

        Real fix, same proven pattern already established for
        OpeningBalanceSession.post(): select_for_update() re-fetches
        the invoice with a real row-level lock INSIDE the atomic
        block, and every business-critical check (status,
        balance_due) re-runs against that locked, authoritative copy
        — not the possibly-stale invoice object the caller happened
        to pass in. The second concurrent request blocks here until
        the first one's transaction commits, then re-checks against
        the FRESH, post-payment balance_due and correctly rejects the
        overpayment, instead of racing. amount>0 is checked BEFORE
        acquiring the lock — pure input validation with no DB
        dependency, no reason to hold a row lock just to reject a
        trivially malformed amount.

        6 Sep 2026 — real, synchronous period-lock guard added,
        found via the same design-review sweep as Q37/Q50, not a
        live incident: this method had NO period-open check at all,
        unlike SupplierPayment.record()/OperatingExpense.record()/
        InternalCashMutation.record(), every one of which already has
        one. Without it, a payment could be recorded — Payment row
        created, Invoice.status flipped to PAID — against an already-
        closed period, while the resulting PaymentReceived event's
        own GL posting silently failed in the background (a FAILED
        Outbox row nobody may ever notice, with the owner believing
        the payment fully succeeded). Checked here, synchronously,
        BEFORE the Payment row is created — matches the exact
        discipline SupplierPayment.record() already established.
        """
        if amount is None or amount <= Decimal("0"):
            raise ValueError("Jumlah pembayaran harus lebih dari nol.")

        # 9 Oct 2026 — PPh 23 + PPh Final UMKM patch. Only ever set for
        # an INSTITUTIONAL/badan customer who withheld PPh 23 directly
        # at the moment of this payment and issued a Bukti Potong —
        # Pak Holan's own confirmed first mechanism. Must never exceed
        # `amount`: the withheld portion is still part of the full
        # settled value (the overpayment guard below already compares
        # the FULL `amount` against balance_due, unchanged by this —
        # the customer's invoice is settled for `amount` regardless of
        # how much of it physically landed in cash/bank vs. was
        # withheld at source).
        withheld = pph23_withheld_amount if pph23_withheld_amount is not None else Decimal("0")
        if withheld < Decimal("0"):
            raise ValueError("Jumlah PPh 23 yang dipotong tidak boleh negatif.")
        if withheld > amount:
            raise ValueError(
                f"Jumlah PPh 23 yang dipotong ({withheld}) tidak boleh melebihi "
                f"jumlah pembayaran ({amount})."
            )

        with transaction.atomic():
            from apps.invoicing.models import Invoice
            locked_invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)

            # 15 Sep 2026 — real fix: a second (or third...) partial
            # payment must still be accepted once the invoice has
            # already moved to PARTIALLY_PAID from an earlier one —
            # the exact real "deposit now, balance later" case this
            # whole method already existed to support. Before this
            # fix, introducing PARTIALLY_PAID at all would have
            # accidentally BLOCKED every payment after the first
            # partial one, since this check only ever accepted ISSUED.
            if locked_invoice.status not in ("ISSUED", "PARTIALLY_PAID"):
                raise ValueError(
                    f"Tidak bisa mencatat pembayaran untuk invoice berstatus "
                    f"'{locked_invoice.get_status_display()}' — invoice harus "
                    f"berstatus 'Diterbitkan' atau 'Dibayar Sebagian' terlebih dahulu."
                )
            if amount > locked_invoice.balance_due:
                raise ValueError(
                    f"Jumlah pembayaran ({amount}) melebihi sisa tagihan "
                    f"({locked_invoice.balance_due}) — kelebihan bayar belum "
                    f"didukung."
                )

            # 5 Sep 2026 — real fix: resolved ONCE, reused for both
            # the real stored received_at AND the event's own frozen
            # transaction_date — the same value, never two
            # independent reads that could theoretically drift apart.
            received_at_resolved = received_at or timezone.now()

            # timezone.is_aware() guard — localtime() requires an
            # aware datetime; falls back to the raw date rather than
            # crash if received_at was ever passed in naive. Computed
            # BEFORE the period check below, since that check needs
            # the real business date too — same single value used
            # for both, never two independent derivations.
            if timezone.is_aware(received_at_resolved):
                transaction_date = timezone.localtime(received_at_resolved).date()
            else:
                transaction_date = received_at_resolved.date()

            from apps.accounting.models import AccountingPeriod
            AccountingPeriod.assert_open_for_posting(locked_invoice.organization, transaction_date)

            payment = cls.objects.create(
                organization=locked_invoice.organization,
                invoice=locked_invoice,
                amount=amount,
                method=method,
                received_at=received_at_resolved,
                reference=reference,
                notes=notes,
                # 10 Oct 2026 — PPh 23 + PPh Final UMKM patch, follow-
                # up. `withheld` is already the real, validated,
                # non-null Decimal resolved above (defaults to 0) —
                # the exact same value that goes into the
                # PaymentReceived event below, now also actually
                # stored on the row so it survives past the event bus.
                pph23_withheld_amount=withheld,
                received_by=received_by,
            )

            from apps.core.events.bus import default_bus
            from apps.payments.events import PaymentReceived
            default_bus.publish(PaymentReceived(
                organization_id=locked_invoice.organization_id,
                invoice_id=locked_invoice.id,
                payment_id=payment.id,
                amount=amount,
                method=method,
                # 2 Sep 2026 — real UX fix: an already-frozen snapshot
                # field on Invoice, threaded one hop further into the
                # event payload — no new query, no new source of
                # truth. See PaymentReceived's own docstring.
                customer_name=locked_invoice.customer_name_snapshot,
                # 5 Sep 2026 — real fix: the actual business date this
                # payment happened on, not publish-time. See
                # PaymentReceived.transaction_date's own docstring.
                transaction_date=transaction_date,
                # 9 Oct 2026 — PPh 23 + PPh Final UMKM patch. See the
                # guard above and PaymentReceived.pph23_withheld_amount's
                # own docstring.
                pph23_withheld_amount=withheld,
            ))

            # locked_invoice.balance_due re-queries payments.all()
            # fresh — the just-created row above is already visible
            # within this same transaction (read-your-own-writes),
            # so this correctly reflects the real, post-payment state.
            #
            # 15 Sep 2026 — real, single derivation replacing the old
            # PAID-only branch: every payment now recomputes the
            # CORRECT target status from the real, current
            # balance_due, rather than only ever handling the
            # fully-settled case and silently leaving a genuine
            # partial payment's status untouched. A no-op when the
            # invoice is already at its correct target status (e.g. a
            # second partial payment that still doesn't clear the
            # balance) — never a redundant write.
            if locked_invoice.balance_due <= Decimal("0"):
                new_invoice_status = "PAID"
            else:
                new_invoice_status = "PARTIALLY_PAID"
            if locked_invoice.status != new_invoice_status:
                locked_invoice.status = new_invoice_status
                locked_invoice.save(update_fields=["status"])

        return payment


class Refund(TenantScopedModel):
    """
    One real refund issued against one fully-PAID Invoice — the
    inverse of Payment. Reuses Payment.METHOD_CHOICES directly; a
    refund's own method is genuinely independent of how the original
    payment(s) came in.

    Deliberately full-invoice-only — Refund.record() requires status
    == "PAID" and always refunds the invoice's full total_paid, never
    a partial amount.
    """
    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invoice = models.ForeignKey(
        "invoicing.Invoice", on_delete=models.PROTECT, related_name="refunds",
        verbose_name="Invoice",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    method = models.CharField(
        max_length=20, choices=Payment.METHOD_CHOICES, default="cash", verbose_name="Metode",
    )
    refunded_at = models.DateTimeField(verbose_name="Waktu Refund")
    reference = models.CharField(
        max_length=100, blank=True, verbose_name="Referensi",
        help_text="Nomor transfer, ID transaksi refund, dll — opsional.",
    )
    notes = models.TextField(blank=True, verbose_name="Catatan")
    refunded_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Diproses Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Refund"
        verbose_name_plural  = "Refunds"
        ordering             = ["refunded_at"]

    def __str__(self):
        return f"{self.invoice.number} — refund {self.amount} ({self.get_method_display()})"

    def _resolve_organization(self):
        return self.invoice.organization

    @classmethod
    def record(cls, *, invoice, method="cash", refunded_at=None, reference="", notes="", refunded_by=None):
        """
        The one real entry point for recording a refund — never
        construct Refund directly. Deliberately no `amount` argument:
        the refund always covers the invoice's full total_paid.

        Sets Invoice.status to "CANCELLED" the moment the refund is
        recorded — same "one action does both the money and the
        status" symmetry as Payment.record()'s own transition to
        PAID, just inverted.
        """
        from apps.accounting.models import AccountingPeriod
        from apps.accounting.periods import assert_not_future, safe_local_date

        refunded_at = refunded_at or timezone.now()
        refunded_on = safe_local_date(refunded_at)
        assert_not_future(refunded_on, "Tanggal Refund")

        with transaction.atomic():
            # 26 Dec 2026 — same guards as Payment.record(): the row lock (two
            # devices can't both refund) and the closed-month check.
            invoice.lock_row("status")
            if invoice.status != "PAID":
                raise ValueError(
                    f"Tidak bisa memproses refund untuk invoice berstatus "
                    f"'{invoice.get_status_display()}' — invoice harus berstatus "
                    f"'Lunas' terlebih dahulu."
                )
            if invoice.total_pph23_withheld > Decimal("0"):
                # The cash that came in was less than the invoice, and the
                # rest sits in 1205. How to undo that is a tax question
                # (asked to Pak Holan, 26 Dec 2026); refused until answered,
                # rather than paying out money that never came in.
                raise ValueError(
                    "Refund untuk invoice dengan potongan PPh 23 belum didukung — "
                    "hubungi admin Arthasee."
                )
            amount = invoice.total_paid
            if amount <= Decimal("0"):
                raise ValueError("Invoice ini tidak memiliki riwayat pembayaran untuk di-refund.")
            AccountingPeriod.assert_open_for_posting(invoice.organization, refunded_on)

            refund = cls.objects.create(
                organization=invoice.organization,
                invoice=invoice,
                amount=amount,
                method=method,
                refunded_at=refunded_at,
                reference=reference,
                notes=notes,
                refunded_by=refunded_by,
            )

            invoice.status = "CANCELLED"
            invoice.save(update_fields=["status"])

            from apps.core.events.bus import default_bus
            from apps.invoicing.events import InvoiceRefunded
            default_bus.publish(InvoiceRefunded(
                organization_id=invoice.organization_id,
                invoice_id=invoice.id,
                refund_id=refund.id,
                issued_event_id=invoice.issued_event_id,
                amount=amount,
                method=method,
                # 6 Sep 2026 — real audit-trail fix: refunded_by was
                # already a real parameter here, stored on the Refund
                # row itself, just never threaded one hop further
                # into the event payload. See
                # InvoiceRefunded.refunded_by's own docstring.
                refunded_by=refunded_by.id if refunded_by else None,
                transaction_date=refunded_on,
            ))

        return refund


class SupplierPayment(TenantScopedModel):
    """
    One real payment made TO a supplier against one SupplierInvoice
    (Sprint 3, Task 3.3) — mirrors Refund's own shape exactly
    (full-amount-only), not Payment's partial-amount support. Reuses
    Payment.METHOD_CHOICES directly, same as Refund does.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier_invoice = models.ForeignKey(
        "purchasing.SupplierInvoice", on_delete=models.PROTECT, related_name="supplier_payments",
        verbose_name="Invoice Supplier",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    method = models.CharField(
        max_length=20, choices=Payment.METHOD_CHOICES, default="bank_transfer", verbose_name="Metode",
    )
    paid_at = models.DateTimeField(verbose_name="Waktu Dibayar")
    reference = models.CharField(
        max_length=100, blank=True, verbose_name="Referensi",
        help_text="Nomor transfer, referensi pembayaran, dll — opsional.",
    )
    notes = models.TextField(blank=True, verbose_name="Catatan")
    paid_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Dibayar Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Supplier Payment"
        verbose_name_plural  = "Supplier Payments"
        ordering             = ["paid_at"]

    def __str__(self):
        return f"{self.supplier_invoice.number} — {self.amount} ({self.get_method_display()})"

    def _resolve_organization(self):
        return self.supplier_invoice.organization

    @classmethod
    def record(cls, *, supplier_invoice, method="bank_transfer", paid_at=None, reference="", notes="", paid_by=None):
        """
        The one real entry point — never construct SupplierPayment
        directly. Always settles the invoice: amount is not an argument.

        26 Dec 2026 — it pays supplier_invoice.balance_due(), not its full
        amount: goods returned after the invoice arrived already lowered
        Utang in the ledger, so paying the full amount pushed 2001 negative
        (Chris: pay only the remainder). The invoice row is locked, so two
        devices can't both pay it.

        Sets SupplierInvoice.status to "PAID" the moment payment is
        recorded — same "one action does both the money and the
        status" symmetry as Payment.record()/Refund.record().
        """
        with transaction.atomic():
            supplier_invoice.lock_row("status", "amount")
            if supplier_invoice.status != "UNPAID":
                raise ValueError(
                    f"Invoice supplier ini berstatus '{supplier_invoice.get_status_display()}' — "
                    f"tidak bisa dibayar lagi."
                )
            amount = supplier_invoice.balance_due()
            if amount <= Decimal("0"):
                raise ValueError("Tidak ada sisa utang di invoice supplier ini.")

            # 5 Sep 2026 — real fix: resolved ONCE, reused for the
            # period-open check, the real stored paid_at, AND the
            # event's own frozen transaction_date below — same value
            # everywhere, never independently re-derived.
            paid_at_resolved = paid_at or timezone.now()

            from apps.accounting.models import AccountingPeriod
            if timezone.is_aware(paid_at_resolved):
                paid_at_local_date = timezone.localtime(paid_at_resolved).date()
            else:
                paid_at_local_date = paid_at_resolved.date()
            AccountingPeriod.assert_open_for_posting(
                supplier_invoice.organization, paid_at_local_date
            )
            payment = cls.objects.create(
                organization=supplier_invoice.organization,
                supplier_invoice=supplier_invoice,
                amount=amount,
                method=method,
                paid_at=paid_at_resolved,
                reference=reference,
                notes=notes,
                paid_by=paid_by,
            )

            supplier_invoice.status = "PAID"
            supplier_invoice.save(update_fields=["status"])

            from apps.core.events.bus import default_bus
            from apps.payments.events import SupplierPaymentMade
            default_bus.publish(SupplierPaymentMade(
                organization_id=supplier_invoice.organization_id,
                supplier_invoice_id=supplier_invoice.id,
                supplier_payment_id=payment.id,
                amount=amount,
                method=method,
                # 2 Sep 2026 — real UX fix: no existing snapshot field
                # for this one (unlike Invoice's own
                # customer_name_snapshot), so a live read at the
                # moment of payment, captured once. See
                # SupplierPaymentMade's own docstring.
                supplier_name=supplier_invoice.supplier.name,
                # 5 Sep 2026 — real fix: the actual business date this
                # payment happened on. See SupplierPaymentMade.
                # transaction_date's own docstring.
                transaction_date=paid_at_local_date,
            ))

        return payment


class OperatingExpenseSequence(TenantScopedModel):
    """Mirrors QuickPurchaseSequence exactly — same real numbering pattern."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Operating Expense Sequence"
        verbose_name_plural  = "Operating Expense Sequences"
        unique_together      = [("organization",)]

    def __str__(self):
        return f"{self.organization}: {self.last_sequence}"

    @classmethod
    def next_number(cls, organization):
        seq, _ = cls.objects.select_for_update().get_or_create(
            organization=organization, defaults={"last_sequence": 0},
        )
        seq.last_sequence += 1
        seq.save(update_fields=["last_sequence"])
        return seq.last_sequence


class OperatingExpense(TenantScopedModel):
    """
    A real, immediate cash outflow for a recurring operating cost —
    salary, rent, utilities, and so on. Made's own confirmed real
    request, 27 Aug meeting: a guided "Catat Beban Operasional" form,
    a real alternative to the generic Manual Adjusting Journal for
    exactly this recurring, routine kind of entry — no account codes,
    no debit/credit thinking required from Made himself.

    Lives here, not apps.purchasing — same Roadmap precedent already
    established for SupplierPayment: this is a real money-OUT event,
    not a purchasing concept.

    Deliberately single-line, unlike QuickPurchase's own multi-line
    design — one real expense payment is one category, one amount,
    one real transaction. No need to reinvent QuickPurchase's own
    multi-item complexity for a fundamentally simpler real-world fact.

    `account` is restricted to real, active EXPENSE-type accounts,
    EXCLUDING 6004 (Beban Penyusutan) — enforced in record() below,
    not just the frontend dropdown. 6004 is reserved for the real,
    separate depreciation engine (non-cash, credits a contra-asset
    account, not Cash/Bank) — posting a depreciation entry through
    this Cash/Bank-only form would produce a real, wrong journal
    entry, not just a cosmetic mismatch.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number          = models.CharField(max_length=30, editable=False, verbose_name="Nomor")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="operating_expenses",
        verbose_name="Akun Beban",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    method = models.CharField(
        max_length=10, choices=[("cash", "Tunai"), ("bank", "Transfer Bank")],
        default="cash", verbose_name="Metode Pembayaran",
        # Deliberately only cash/bank, not Payment's own full
        # METHOD_CHOICES (qris/card/other) — matches QuickPurchase's
        # own real, confirmed 2-option payment_method exactly, since
        # this is the same "paid on the spot, cash or bank" real-
        # world event, not a customer-facing payment method choice.
    )
    paid_at = models.DateTimeField(verbose_name="Waktu Dibayar")
    # Made's own confirmed call, 27 Aug: optional attribution to a
    # specific mechanic, ONLY meaningful for Gaji Karyawan (6001) —
    # helps track labor efficiency against Made's own real
    # Rp15.000.000/bulan target per mechanic (see apps.workorders'
    # own Mechanic model). Nullable even for 6001 — "All / Lump Sum"
    # is a real, valid choice too; not every payout is attributable
    # to one specific person.
    mechanic = models.ForeignKey(
        "workorders.Mechanic", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="operating_expenses", verbose_name="Mekanik",
    )
    reference = models.CharField(
        max_length=100, blank=True, verbose_name="Referensi",
        help_text="Nomor kwitansi/struk, jika ada.",
    )
    notes = models.TextField(blank=True, verbose_name="Catatan")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Operating Expense"
        verbose_name_plural  = "Operating Expenses"
        ordering             = ["-paid_at"]
        unique_together      = [("organization", "number")]

    def __str__(self):
        return f"{self.number} — {self.account.name} ({self.amount})"

    def _resolve_organization(self):
        return self.account.organization

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            self.sequence_number = OperatingExpenseSequence.next_number(self.organization)
            self.number = f"EXP/{self.sequence_number:05d}"
        super().save(*args, **kwargs)

    @classmethod
    def record(
        cls, *, organization, account, amount, method="cash",
        paid_at=None, mechanic=None, reference="", notes="", created_by=None,
    ):
        """
        The one real entry point — never construct OperatingExpense
        directly. Real validation, not just a UI suggestion:
          - account must be a real, active EXPENSE-type account,
            excluding 6004 (see class docstring for why).
          - mechanic can only be set when account.code == "6001" —
            stops nonsensical data ("mechanic X got paid for rent")
            at the source, not just discouraged by the form.
        """
        if account.account_type != account.AccountType.EXPENSE:
            raise ValueError(f"Akun {account.code} bukan akun Beban (Expense).")
        if account.code == "6004":
            raise ValueError(
                "Akun 6004 (Beban Penyusutan) tidak bisa dicatat di sini — "
                "penyusutan aset memiliki alur pencatatan tersendiri."
            )
        if mechanic is not None and account.code != "6001":
            raise ValueError("Mekanik hanya bisa dipilih untuk akun 6001 (Beban Gaji Karyawan).")
        if amount is None or amount <= Decimal("0"):
            raise ValueError("Jumlah beban harus lebih dari nol.")

        with transaction.atomic():
            from apps.accounting.models import AccountingPeriod
            resolved_paid_at = paid_at or timezone.now()
            from apps.accounting.periods import safe_local_date
            paid_on = safe_local_date(resolved_paid_at)
            AccountingPeriod.assert_open_for_posting(organization, paid_on)

            expense = cls.objects.create(
                organization=organization, account=account, amount=amount,
                method=method, paid_at=resolved_paid_at, mechanic=mechanic,
                reference=reference, notes=notes, created_by=created_by,
            )

            from apps.core.events.bus import default_bus
            from apps.payments.events import OperatingExpenseRecorded
            default_bus.publish(OperatingExpenseRecorded(
                organization_id=organization.id,
                operating_expense_id=expense.id,
                account_code=account.code,
                # 2 Sep 2026 — real UX fix: already resolved above to
                # validate account_type/6004-exclusion — no extra
                # query, just threading a value already in hand. See
                # OperatingExpenseRecorded's own docstring.
                account_name=account.name,
                method=method,
                amount=amount,
                # 28 Aug 2026 — real bug fix: the real, user-chosen
                # paid_at date, not "whenever this event happens to
                # get published" — see OperatingExpenseRecorded's own
                # docstring for the full story.
                transaction_date=paid_on,
            ))

        return expense


class TaxRemittanceSequence(TenantScopedModel):
    """Mirrors OperatingExpenseSequence exactly — same real numbering pattern."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Tax Remittance Sequence"
        verbose_name_plural  = "Tax Remittance Sequences"
        unique_together      = [("organization",)]

    def __str__(self):
        return f"{self.organization}: {self.last_sequence}"

    @classmethod
    def next_number(cls, organization):
        seq, _ = cls.objects.select_for_update().get_or_create(
            organization=organization, defaults={"last_sequence": 0},
        )
        seq.last_sequence += 1
        seq.save(update_fields=["last_sequence"])
        return seq.last_sequence


class TaxRemittance(TenantScopedModel):
    """
    One real monthly tax payment to the state — 9 Oct 2026, scoped
    and designed with Chris, grounded in Pak Holan's real, confirmed
    answers (see the "PPh23 Questions for Pak Holan" doc). Two real
    cases, told apart by tax_type — see TaxRemittanceRecorded's own
    docstring (apps/payments/events.py) for the full accounting
    story of each.

    Deliberately NOT automatic at period close (Decision #2, 9 Oct
    2026) — the owner/accountant sees a SUGGESTED amount (see
    suggested_pph_umkm_final/suggested_pph23_self_remit below) and
    must explicitly confirm before anything is actually recorded,
    same manual-gate discipline AccountingPeriod.close() itself
    already requires for closing a period — Principle: closing a
    period (or settling a tax obligation) is a deliberate owner
    action, never a silent cron.

    PPh Unifikasi (withholding on money the bengkel pays OUT — rent,
    outside mechanics) is a separate, later, not-yet-scoped feature
    area — deliberately NOT a third tax_type choice here.
    """
    TAX_TYPE_CHOICES = [
        ("pph23_self_remit", "PPh 23 Disetor Sendiri"),
        ("pph_umkm_final",   "PPh Final UMKM (PP 55/2022)"),
    ]
    # Frozen mapping, not a live lookup — same "decided once, never
    # re-derived from something that could shift" discipline every
    # other account_code in this file already follows.
    ACCOUNT_CODE_BY_TAX_TYPE = {
        "pph23_self_remit": "1205",
        "pph_umkm_final":   "6006",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number          = models.CharField(max_length=30, editable=False, verbose_name="Nomor")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    tax_type     = models.CharField(max_length=20, choices=TAX_TYPE_CHOICES, verbose_name="Jenis Pajak")
    period_year  = models.PositiveIntegerField(verbose_name="Tahun Periode")
    period_month = models.PositiveIntegerField(verbose_name="Bulan Periode")
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    method = models.CharField(
        max_length=10, choices=[("cash", "Tunai"), ("bank", "Transfer Bank")],
        default="bank", verbose_name="Metode Pembayaran",
        # Real tax remittances are overwhelmingly bank transfers
        # (billing-code/NTPN payment via bank or e-wallet) — "bank"
        # default, not "cash" like OperatingExpense, reflecting that
        # real-world difference; "cash" is still a valid choice.
    )
    paid_at = models.DateTimeField(verbose_name="Waktu Dibayar")
    reference = models.CharField(
        max_length=100, blank=True, verbose_name="Referensi",
        help_text="Nomor NTPN/bukti setor, jika ada.",
    )
    notes = models.TextField(blank=True, verbose_name="Catatan")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Tax Remittance"
        verbose_name_plural  = "Tax Remittances"
        ordering             = ["-paid_at"]
        unique_together      = [
            ("organization", "number"),
            # One real remittance per tax_type per month, per org —
            # a second attempt for the same month is a correction to
            # the first, never a silent duplicate posting.
            ("organization", "tax_type", "period_year", "period_month"),
        ]

    def __str__(self):
        return f"{self.number} — {self.get_tax_type_display()} ({self.amount})"

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            self.sequence_number = TaxRemittanceSequence.next_number(self.organization)
            self.number = f"TAX/{self.sequence_number:05d}"
        super().save(*args, **kwargs)

    @classmethod
    def record(
        cls, *, organization, tax_type, period_year, period_month, amount,
        method="bank", paid_at=None, reference="", notes="", created_by=None,
    ):
        """
        The one real entry point — never construct TaxRemittance
        directly. Mirrors OperatingExpense.record()'s own shape:
        validate, acquire the period-lock guard BEFORE creating
        anything, create the row, publish the frozen event.
        """
        if tax_type not in dict(cls.TAX_TYPE_CHOICES):
            raise ValueError(f"Jenis pajak {tax_type!r} tidak dikenal.")
        if amount is None or amount <= Decimal("0"):
            raise ValueError("Jumlah setoran pajak harus lebih dari nol.")

        with transaction.atomic():
            from apps.accounting.models import Account, AccountingPeriod
            resolved_paid_at = paid_at or timezone.now()
            if timezone.is_aware(resolved_paid_at):
                transaction_date = timezone.localtime(resolved_paid_at).date()
            else:
                transaction_date = resolved_paid_at.date()
            AccountingPeriod.assert_open_for_posting(organization, transaction_date)

            account_code = cls.ACCOUNT_CODE_BY_TAX_TYPE[tax_type]
            account = Account.resolve(organization, account_code)

            remittance = cls.objects.create(
                organization=organization, tax_type=tax_type,
                period_year=period_year, period_month=period_month,
                amount=amount, method=method, paid_at=resolved_paid_at,
                reference=reference, notes=notes, created_by=created_by,
            )

            from apps.core.events.bus import default_bus
            from apps.payments.events import TaxRemittanceRecorded
            default_bus.publish(TaxRemittanceRecorded(
                organization_id=organization.id,
                tax_remittance_id=remittance.id,
                tax_type=tax_type,
                account_code=account.code,
                account_name=account.name,
                method=method,
                amount=amount,
                transaction_date=transaction_date,
                period_year=period_year,
                period_month=period_month,
            ))

        return remittance

    @classmethod
    def suggested_pph_umkm_final(cls, organization, year, month):
        """
        0.5% x this month's total sparepart/parts revenue — PPh
        Final UMKM's own real, confirmed base (Chris, via a real
        invoice: Rp300.000 parts -> Rp1.500 tax; jasa excluded).
        Trigger confirmed by Pak Holan as month-end AGGREGATE,
        unlike PPh23's per-payment trigger below — so this reads
        InvoiceIssued events (not PaymentReceived), aggregated
        over the whole calendar month, regardless of whether those
        invoices have been paid yet.

        Reads the real Outbox directly (apps.core.models.Outbox),
        not recomputed from live Invoice/line-item state — same
        "trust the real ledger" discipline InvoiceRefunded's own
        docstring already established elsewhere in this codebase.
        Every InvoiceIssued event's own frozen parts_amount is
        exactly the figure that was actually posted (Cr Parts
        Revenue, 4002) for that invoice.

        Returns a plain Decimal, rounded to 2 places — a SUGGESTION
        only, never auto-recorded (see class docstring).
        """
        from apps.core.models import Outbox

        total_parts = Decimal("0")
        qs = Outbox.objects.filter(organization=organization, event_type="InvoiceIssued")
        for row in qs.iterator():
            occurred = row.occurred_at
            local = timezone.localtime(occurred) if timezone.is_aware(occurred) else occurred
            if local.year == year and local.month == month:
                total_parts += Decimal(str(row.payload.get("parts_amount", "0")))
        return (total_parts * Decimal("0.005")).quantize(Decimal("0.01"))

    @classmethod
    def suggested_pph23_self_remit(cls, organization, year, month):
        """
        2% x the jasa-proportional share of this month's PAYMENTS
        from INDIVIDUAL/OP customers that did NOT already have PPh
        23 withheld at payment (pph23_withheld_amount == 0) — the
        real gross-up case Pak Holan confirmed (an institutional
        customer withholds directly, already captured on the
        Payment itself via PaymentReceived.pph23_withheld_amount;
        this function only ever covers the OTHER case). Trigger
        confirmed by Chris as payment date (cash basis) — unlike
        PPh UMKM above, this reads PaymentReceived events, not
        InvoiceIssued ones.

        The jasa proportion is a genuine, deliberate LIVE read of
        each payment's own Invoice/Customer — not a replay of an
        already-posted figure, so re-deriving live here is
        correct, not a "trust the ledger" violation: this is a
        forward-looking estimate for a tax not yet recorded, the
        exact same role OperatingExpense's own suggested-amount
        concept would play if one existed for it. Invoice has no
        stored service/parts split of its own (only InvoiceIssued's
        frozen event payload does, and that event's own total can
        differ from any ONE later installment payment when an
        invoice is paid across multiple payments) — so the ratio
        is computed fresh from each invoice's own real line items.

        Returns a plain Decimal, rounded to 2 places — a SUGGESTION
        only, never auto-recorded (see class docstring).
        """
        from apps.core.models import Outbox
        from apps.invoicing.models import Invoice

        total_tax = Decimal("0")
        qs = Outbox.objects.filter(organization=organization, event_type="PaymentReceived")
        for row in qs.iterator():
            occurred = row.occurred_at
            local = timezone.localtime(occurred) if timezone.is_aware(occurred) else occurred
            if local.year != year or local.month != month:
                continue

            payload = row.payload
            withheld = Decimal(str(payload.get("pph23_withheld_amount") or "0"))
            if withheld > Decimal("0"):
                continue  # already withheld by an institutional customer.

            invoice = Invoice.objects.filter(organization=organization, pk=payload["invoice_id"]).first()
            if invoice is None:
                continue
            customer = invoice.service_record.vehicle.customer
            if customer.customer_type != "INDIVIDUAL":
                continue

            invoice_total = invoice.total
            if invoice_total <= Decimal("0"):
                continue
            service_subtotal = sum(
                (li.subtotal for li in invoice.line_items.filter(kind="labor")),
                Decimal("0"),
            )
            jasa_ratio = service_subtotal / invoice_total

            payment_amount = Decimal(str(payload["amount"]))
            base = payment_amount * jasa_ratio
            total_tax += base * Decimal("0.02")
        return total_tax.quantize(Decimal("0.01"))


class InternalCashMutationSequence(TenantScopedModel):
    """Mirrors OperatingExpenseSequence exactly — same real numbering pattern."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Internal Cash Mutation Sequence"
        verbose_name_plural  = "Internal Cash Mutation Sequences"
        unique_together      = [("organization",)]

    def __str__(self):
        return f"{self.organization}: {self.last_sequence}"

    @classmethod
    def next_number(cls, organization):
        seq, _ = cls.objects.select_for_update().get_or_create(
            organization=organization, defaults={"last_sequence": 0},
        )
        seq.last_sequence += 1
        seq.save(update_fields=["last_sequence"])
        return seq.last_sequence


class InternalCashMutation(TenantScopedModel):
    """
    A real internal movement of cash between the till and the bank —
    NOT a customer or supplier transaction, and NEVER touches any
    Revenue/COGS/Expense account. 1 Sep 2026 — Made's own confirmed
    real request, arrived at while designing the Kas Harian
    dashboard: real workshops move physical cash to the bank
    regularly (theft-risk management), and this system had no way to
    record that real fact.

    Deliberately restricted to Cash (1001) <-> Bank (1101) only in
    v1 — Chris's own confirmed scope call, same "don't build real
    multi-bank-account tracking speculatively" discipline already
    applied to Open Decision #10 (per-supplier cost tracking) and
    Asset's own no-salvage-value call. A specific bank channel name
    (BCA, Mandiri, QRIS) is cosmetic-only, carried in `note` for
    display — never a real ledger distinction; see Roadmap COA
    Blueprint, 1101 (Bank), for why there's only one real bank
    account in the COA today.

    Single real write path, mirrors OperatingExpense's own skeleton
    exactly — same numbered-document pattern (`MUT/00001`), same
    "one classmethod is the only real entry point" discipline.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number          = models.CharField(max_length=30, editable=False, verbose_name="Nomor")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    from_account_code = models.CharField(max_length=10, verbose_name="Dari Akun")
    to_account_code   = models.CharField(max_length=10, verbose_name="Ke Akun")
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah")
    transaction_date = models.DateField(verbose_name="Tanggal Transaksi")
    note = models.CharField(
        max_length=255, blank=True, verbose_name="Catatan",
        help_text="Cosmetic only — e.g. 'Transfer BCA'. No real per-bank "
                  "ledger account exists yet; see Roadmap Open Decisions.",
    )
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    # Same restriction InternalCashMutationRecorded's own docstring
    # states as a hard architectural fact — enforced here too, not
    # just described, since record() is the one real place that can
    # actually stop bad data from ever being created.
    ALLOWED_ACCOUNT_CODES = {"1001", "1101"}

    class Meta:
        verbose_name        = "Internal Cash Mutation"
        verbose_name_plural  = "Internal Cash Mutations"
        ordering             = ["-transaction_date", "-sequence_number"]
        unique_together      = [("organization", "number")]

    def __str__(self):
        return f"{self.number} — {self.from_account_code} → {self.to_account_code} ({self.amount})"

    def _resolve_organization(self):
        # Set directly at creation (see record() below) — no FK to
        # derive it from, same as OperatingExpense derives it via
        # account.organization; this model has no such FK, so
        # organization is passed explicitly instead.
        return self.organization

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            self.sequence_number = InternalCashMutationSequence.next_number(self.organization)
            self.number = f"MUT/{self.sequence_number:05d}"
        super().save(*args, **kwargs)

    @classmethod
    def record(
        cls, *, organization, from_account_code, to_account_code, amount,
        transaction_date=None, note="", created_by=None,
    ):
        """
        The one real entry point — never construct
        InternalCashMutation directly. Real validation, not just a
        UI suggestion:
          - both account codes must be real Cash/Bank codes (1001 or
            1101), and must differ from each other.
          - amount must be positive.
        """
        if from_account_code not in cls.ALLOWED_ACCOUNT_CODES or to_account_code not in cls.ALLOWED_ACCOUNT_CODES:
            raise ValueError(
                "Mutasi kas internal hanya didukung antara Kas (1001) dan "
                "Bank (1101) pada v1."
            )
        if from_account_code == to_account_code:
            raise ValueError("Akun asal dan akun tujuan tidak boleh sama.")
        if amount is None or amount <= Decimal("0"):
            raise ValueError("Jumlah mutasi harus lebih dari nol.")

        with transaction.atomic():
            from apps.accounting.models import AccountingPeriod
            from apps.accounting.periods import safe_local_date
            resolved_date = transaction_date or safe_local_date(timezone.now())
            AccountingPeriod.assert_open_for_posting(organization, resolved_date)

            mutation = cls(
                organization=organization,
                from_account_code=from_account_code,
                to_account_code=to_account_code,
                amount=amount,
                transaction_date=resolved_date,
                note=note,
                created_by=created_by,
            )
            mutation.save()

            from apps.core.events.bus import default_bus
            from apps.payments.events import InternalCashMutationRecorded
            default_bus.publish(InternalCashMutationRecorded(
                organization_id=organization.id,
                internal_cash_mutation_id=mutation.id,
                from_account_code=from_account_code,
                to_account_code=to_account_code,
                amount=amount,
                transaction_date=resolved_date,
            ))

        return mutation
