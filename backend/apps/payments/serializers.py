# =============================================================================
# === backend/apps/payments/serializers.py ===
# =============================================================================
from decimal import Decimal

from rest_framework import serializers

from .models import (InternalCashMutation, OperatingExpense, Payment, Refund,
                     SupplierPayment, TaxRemittance)


class PaymentSerializer(serializers.ModelSerializer):
    received_by_name = serializers.CharField(
        source="received_by.full_name", read_only=True, default=None,
    )

    class Meta:
        model  = Payment
        fields = [
            "id", "invoice", "amount", "method", "received_at",
            "reference", "notes", "pph23_withheld_amount",
            "received_by", "received_by_name", "created_at",
        ]
        # 10 Oct 2026 — PPh 23 + PPh Final UMKM patch, follow-up:
        # pph23_withheld_amount joins read_only_fields for the exact
        # same reason "amount" itself isn't listed there — this
        # serializer is only ever used for the RESPONSE representation
        # (PaymentSerializer(payment).data); real writes always go
        # through Payment.record()'s own validated
        # pph23_withheld_amount parameter (see PaymentRecordSerializer
        # for the actual write-side input), never through a generic
        # .save() on this serializer.
        read_only_fields = [
            "id", "invoice", "pph23_withheld_amount",
            "received_by", "received_by_name", "created_at",
        ]


class PaymentRecordSerializer(serializers.Serializer):
    """
    Write-only input validation for POST /api/invoices/<id>/payments/.

    pph23_withheld_amount, added 9 Oct 2026 — PPh 23 + PPh Final UMKM
    patch. Optional, defaults to 0 — only meaningful for an
    INSTITUTIONAL/badan customer who withheld PPh 23 directly at this
    payment and issued a Bukti Potong (Pak Holan's own confirmed
    first mechanism); the view surfaces this field in the UI only for
    that customer type, but validation itself (<= amount, >= 0) lives
    in Payment.record(), not here — this serializer only checks it is
    a non-negative decimal.
    """
    amount      = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method      = serializers.ChoiceField(choices=Payment.METHOD_CHOICES, default="cash")
    received_at = serializers.DateTimeField(required=False, allow_null=True)
    reference   = serializers.CharField(required=False, allow_blank=True, default="")
    notes       = serializers.CharField(required=False, allow_blank=True, default="")
    pph23_withheld_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0"),
        required=False, allow_null=True, default=None,
    )


class RefundSerializer(serializers.ModelSerializer):
    refunded_by_name = serializers.CharField(
        source="refunded_by.full_name", read_only=True, default=None,
    )

    class Meta:
        model  = Refund
        fields = [
            "id", "invoice", "amount", "method", "refunded_at",
            "reference", "notes", "refunded_by", "refunded_by_name", "created_at",
        ]
        read_only_fields = ["id", "invoice", "amount", "refunded_by", "refunded_by_name", "created_at"]


class RefundRecordSerializer(serializers.Serializer):
    """
    Write-only input for POST /api/invoices/<id>/refund/. No amount
    field — a refund always covers the invoice's full total_paid.
    """
    method    = serializers.ChoiceField(choices=Payment.METHOD_CHOICES, default="cash")
    reference = serializers.CharField(required=False, allow_blank=True, default="")
    notes     = serializers.CharField(required=False, allow_blank=True, default="")


class SupplierPaymentSerializer(serializers.ModelSerializer):
    paid_by_name = serializers.CharField(source="paid_by.full_name", read_only=True, default=None)

    class Meta:
        model  = SupplierPayment
        fields = [
            "id", "supplier_invoice", "amount", "method", "paid_at",
            "reference", "notes", "paid_by", "paid_by_name", "created_at",
        ]
        read_only_fields = ["id", "supplier_invoice", "amount", "paid_by", "paid_by_name", "created_at"]


class SupplierPaymentRecordSerializer(serializers.Serializer):
    """
    Write-only input for POST /api/supplier-invoices/<id>/pay/. No
    amount field — mirrors RefundRecordSerializer exactly:
    SupplierPayment.record() always pays supplier_invoice.balance_due() —
    the amount less goods returned since (26 Dec 2026). No partial payment.
    """
    method    = serializers.ChoiceField(choices=Payment.METHOD_CHOICES, default="bank_transfer")
    reference = serializers.CharField(required=False, allow_blank=True, default="")
    notes     = serializers.CharField(required=False, allow_blank=True, default="")


class OperatingExpenseSerializer(serializers.ModelSerializer):
    """
    27 Aug 2026 — Made's own confirmed real request. Entirely read-
    only from this serializer's own point of view — always created
    via the real OperatingExpense.record(), never a generic
    serializer.save().
    """
    account_code    = serializers.CharField(source="account.code", read_only=True)
    account_name    = serializers.CharField(source="account.name", read_only=True)
    mechanic_name   = serializers.CharField(source="mechanic.name", read_only=True, default=None)
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default=None)

    class Meta:
        model  = OperatingExpense
        fields = [
            "id", "number", "sequence_number", "account", "account_code", "account_name",
            "amount", "method", "paid_at", "mechanic", "mechanic_name",
            "reference", "notes", "created_by", "created_by_name", "created_at",
        ]
        read_only_fields = fields


class OperatingExpenseRecordSerializer(serializers.Serializer):
    """
    Write-only input for POST /api/operating-expenses/. account_code,
    not an Account UUID — same real-code-as-identifier reasoning
    ManualJournalLineInputSerializer's own account_code field already
    established: a real business-meaningful code, not an opaque
    reference, resolved against the acting organization in the view
    via Account.resolve(), never trusted as a bare lookup.

    Deliberately only cash/bank here, not Payment's own full
    METHOD_CHOICES — matches OperatingExpense.method's own real,
    confirmed 2-option field exactly.
    """
    account_code = serializers.CharField(max_length=10)
    amount       = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method       = serializers.ChoiceField(choices=[("cash", "Tunai"), ("bank", "Transfer Bank")], default="cash")
    paid_at      = serializers.DateTimeField(required=False, allow_null=True)
    mechanic     = serializers.UUIDField(required=False, allow_null=True)
    reference    = serializers.CharField(required=False, allow_blank=True, default="")
    notes        = serializers.CharField(required=False, allow_blank=True, default="")


class InternalCashMutationSerializer(serializers.ModelSerializer):
    """
    1 Sep 2026 — Made's own confirmed real request. Entirely read-
    only from this serializer's own point of view — always created
    via the real InternalCashMutation.record(), never a generic
    serializer.save(), same discipline as OperatingExpenseSerializer
    above.
    """
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default=None)

    class Meta:
        model  = InternalCashMutation
        fields = [
            "id", "number", "sequence_number", "from_account_code", "to_account_code",
            "amount", "transaction_date", "note", "created_by", "created_by_name", "created_at",
        ]
        read_only_fields = fields


class InternalCashMutationRecordSerializer(serializers.Serializer):
    """
    Write-only input for POST /api/internal-cash-mutations/.
    from_account_code/to_account_code are plain strings, not a
    dropdown of Account UUIDs — v1 only ever supports "1001"/"1101"
    (real validation lives in InternalCashMutation.record(), not
    just this field's own choices list, so a future account added to
    the COA under either code can't silently slip through here
    without a real, deliberate change to record() itself).
    """
    ACCOUNT_CODE_CHOICES = [("1001", "Kas (Tunai)"), ("1101", "Bank")]

    from_account_code = serializers.ChoiceField(choices=ACCOUNT_CODE_CHOICES)
    to_account_code   = serializers.ChoiceField(choices=ACCOUNT_CODE_CHOICES)
    amount            = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    transaction_date  = serializers.DateField(required=False, allow_null=True)
    note              = serializers.CharField(required=False, allow_blank=True, default="")


class TaxRemittanceSerializer(serializers.ModelSerializer):
    """
    9 Oct 2026 — PPh 23 + PPh Final UMKM patch. Entirely read-only
    from this serializer's own point of view — always created via
    the real TaxRemittance.record(), never a generic
    serializer.save(), same discipline as OperatingExpenseSerializer.
    """
    tax_type_display = serializers.CharField(source="get_tax_type_display", read_only=True)
    created_by_name   = serializers.CharField(source="created_by.full_name", read_only=True, default=None)

    class Meta:
        model  = TaxRemittance
        fields = [
            "id", "number", "sequence_number", "tax_type", "tax_type_display",
            "period_year", "period_month", "amount", "method", "paid_at",
            "reference", "notes", "created_by", "created_by_name", "created_at",
        ]
        read_only_fields = fields


class TaxRemittanceRecordSerializer(serializers.Serializer):
    """
    Write-only input for POST /api/tax-remittances/.
    """
    tax_type     = serializers.ChoiceField(choices=TaxRemittance.TAX_TYPE_CHOICES)
    period_year  = serializers.IntegerField(min_value=2000, max_value=2100)
    period_month = serializers.IntegerField(min_value=1, max_value=12)
    amount       = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method       = serializers.ChoiceField(choices=[("cash", "Tunai"), ("bank", "Transfer Bank")], default="bank")
    paid_at      = serializers.DateTimeField(required=False, allow_null=True)
    reference    = serializers.CharField(required=False, allow_blank=True, default="")
    notes        = serializers.CharField(required=False, allow_blank=True, default="")
