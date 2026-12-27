# =============================================================================
# === backend/apps/estimates/models.py ===
# =============================================================================
"""
Arthasee — Estimates

Closes the loop Sansan's original flow always needed: Estimasi ->
Persetujuan Pelanggan -> Work Order. Confirmed with Chris/Made:

  - Estimate is purely speculative — EstimateLineItem NEVER touches
    real stock. This is the whole point: a proposed quote for a
    scarce part must not falsely lock inventory away from another
    customer before the customer has even said yes. Only
    Estimate.approve() creates real, stock-deducting
    WorkOrderMaterialLine rows — at the exact moment work is
    actually authorized, not before.
  - Same "mutable speculative record -> real committed record"
    promotion pattern already proven twice in this codebase
    (PartUsage -> Invoice, WorkOrder -> ServiceRecord). Nothing about
    WorkOrder itself changes to support this — Estimate holds a
    nullable pointer to the WorkOrder it produced (mirrors
    WorkOrder.service_record's own direction exactly), and Django's
    reverse accessor means a WorkOrder can always look back at its
    originating Estimate for free.
  - Rejection here is deliberately NOT the same object as
    apps.leads.RejectedQuote. Made's own description of "track
    rejected quotes for pricing decisions" was specifically about the
    pre-arrival, often-brand-new-customer stage. An Estimate always
    has a real Vehicle (the car has physically arrived by the time
    diagnosis/estimation happens) — analytically similar event, but a
    meaningfully different moment in the process. Kept separate for
    v1; revisit unification only if real usage demands it.
  - Invoice pricing is deliberately NOT locked to the approved
    Estimate — Made's own example (a mechanic finding an extra fault
    mid-repair, getting fresh WhatsApp approval) confirms final work
    legitimately diverges from the original quote. The frontend
    should show the original quoted total as a reference at
    invoice-creation time, not enforce it.
"""
import uuid
from decimal import Decimal

from apps.core.models import TenantScopedModel, locks_row
from apps.inventory.models import Part
from django.db import models, transaction


class EstimateSequence(TenantScopedModel):
    """
    One row per organization — plain sequential numbering, same
    choice as WorkOrderSequence (no prefix, no year scoping). Not
    exposed via any API; purely internal plumbing.
    """
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Estimate Sequence"
        verbose_name_plural  = "Estimate Sequences"
        unique_together      = [("organization",)]

    def __str__(self):
        return f"{self.organization}: {self.last_sequence}"

    @classmethod
    def next_number(cls, organization):
        """
        Atomically claims the next sequence number. Must be called
        from inside an atomic block — select_for_update() requires an
        active transaction to attach its row lock to. This exact gap
        (a view creating an Estimate/WorkOrder without wrapping the
        call in transaction.atomic()) already caused a real production
        failure once for WorkOrder; the view layer here wraps
        Estimate creation the same way from the start.
        """
        seq, _ = cls.objects.select_for_update().get_or_create(
            organization=organization, defaults={"last_sequence": 0},
        )
        seq.last_sequence += 1
        seq.save(update_fields=["last_sequence"])
        return seq.last_sequence


class Estimate(TenantScopedModel):
    """
    A proposed, not-yet-authorized quote for a vehicle that has
    already arrived. Genuinely mutable while PENDING; promotes into a
    real WorkOrder on approval, or simply records why on rejection.
    """
    STATUS_CHOICES = [
        ("PENDING",  "Menunggu Persetujuan"),
        ("APPROVED", "Disetujui"),
        ("REJECTED", "Ditolak"),
    ]
    REASON_CHOICES = [
        ("TOO_EXPENSIVE",  "Harga Terlalu Mahal"),
        ("WENT_ELSEWHERE", "Pilih Bengkel Lain"),
        ("POSTPONED",      "Ditunda Dulu"),
        ("NOT_NEEDED",     "Diputuskan Tidak Perlu"),
        ("OTHER",          "Lainnya"),
    ]

    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    vehicle = models.ForeignKey(
        "service.Vehicle", on_delete=models.PROTECT, related_name="estimates", verbose_name="Kendaraan",
    )
    number          = models.CharField(max_length=20, editable=False, verbose_name="Nomor Estimasi")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    status          = models.CharField(max_length=20, choices=STATUS_CHOICES, default="PENDING", verbose_name="Status")

    diagnosis_notes = models.TextField(blank=True, verbose_name="Catatan Diagnosa")

    odometer_km_intake = models.PositiveIntegerField(null=True, blank=True, verbose_name="KM Saat Masuk")

    rejection_reason = models.CharField(max_length=20, choices=REASON_CHOICES, blank=True, verbose_name="Alasan Penolakan")
    rejection_notes   = models.TextField(blank=True, verbose_name="Catatan Penolakan")

    work_order = models.OneToOneField(
        "workorders.WorkOrder", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="estimate", verbose_name="Work Order",
    )

    # 27 Dec 2026 — Golongan Harga: the customer's price group when this
    # estimate was made. None = Reguler. Everything on this job is priced in
    # it; only refresh_prices() changes it, and only while PENDING.
    price_group = models.ForeignKey(
        "service.PriceGroup", on_delete=models.PROTECT, null=True, blank=True,
        editable=False, related_name="estimates", verbose_name="Golongan Harga",
    )

    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Estimate"
        verbose_name_plural  = "Estimates"
        ordering             = ["-created_at"]
        unique_together      = [("organization", "number")]

    def __str__(self):
        return f"EST {self.number} — {self.vehicle.plate_number}"

    def _resolve_organization(self):
        return self.vehicle.organization

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            org = self._resolve_organization()
            self.sequence_number = EstimateSequence.next_number(org)
            self.number = str(self.sequence_number)
        if creating and self.price_group_id is None:
            from apps.service.pricing import effective_group
            self.price_group = effective_group(self.vehicle.customer)
        super().save(*args, **kwargs)

    # ── 27 Dec 2026 — the customer's price group changed ────────────────
    def current_price_group(self):
        from apps.service.pricing import effective_group
        return effective_group(self.vehicle.customer)

    def price_group_changed(self):
        current = self.current_price_group()
        return self.status == "PENDING" and self.price_group_id != (current.pk if current else None)

    def _repriced(self, group):
        """
        [(line, new unit price, list price, Reguler price)] for every line that
        has a list price. A price somebody typed by hand stays as it is: that
        is a line whose price is not the list price it was made with.
        """
        from apps.service.pricing import quote
        result = []
        for line in self.line_items.select_related("part", "service_item").prefetch_related(
            "part__group_prices", "service_item__class_prices",
        ):
            listed, regular = quote(
                vehicle=self.vehicle, group=group, part=line.part, service_item=line.service_item,
            )
            if listed is None:
                continue
            # Lines from before this existed have no list_price: they were Reguler.
            made_with = regular if line.list_price is None else line.list_price
            result.append((line, listed if line.unit_price == made_with else line.unit_price, listed, regular))
        return result

    def total_after_refresh(self):
        """What the total becomes if refresh_prices() is used now."""
        new = {line.pk: price for line, price, _, _ in self._repriced(self.current_price_group())}
        return sum((li.quantity * new.get(li.pk, li.unit_price) for li in self.line_items.all()), Decimal("0"))

    @locks_row("status", "price_group_id")
    def refresh_prices(self):
        """"Perbarui harga": take over the customer's current price group."""
        if self.status != "PENDING":
            raise ValueError("Estimasi ini sudah diputuskan — harganya tidak bisa diubah.")
        group = self.current_price_group()
        for line, price, listed, regular in self._repriced(group):
            line.unit_price, line.list_price, line.regular_price = price, listed, regular
            line.save(update_fields=["unit_price", "list_price", "regular_price"])
        self.price_group = group
        self.save(update_fields=["price_group", "updated_at"])

    @locks_row("status")
    def approve(self, approved_by=None):
        """
        Promotes this Estimate into a real WorkOrder. Every part-kind
        line becomes a genuine WorkOrderMaterialLine — the exact
        moment stock actually moves, never before this call. Labor
        lines become plain WorkOrderJobLine descriptions with NO price.

        16 Oct 2026 (Phase 21, Task 21.1) -- this used to fold the
        quoted price into the description ("Tune-up (estimasi Rp
        350.000)"). Made's rule, 12 Sep note: "Di WO tidak boleh muncul
        harga!" The quoted price stays on the EstimateLineItem itself,
        which is where the invoice will read it from.
        """
        # Local import, same cross-app reasoning as every other
        # local import in this project (e.g. WorkOrder.close()'s own
        # ServiceRecord import) — apps.estimates depends on
        # apps.letters, not the other way around.
        from apps.letters.models import OutgoingLetter
        from apps.workorders.models import (WorkOrder, WorkOrderJobLine,
                                            WorkOrderMaterialLine)

        if self.status != "PENDING":
            raise ValueError("Hanya estimasi yang masih menunggu persetujuan yang bisa disetujui.")

        with transaction.atomic():
            work_order = WorkOrder.objects.create(
                organization=self.organization, vehicle=self.vehicle, created_by=approved_by,
                # Carries the diagnosis forward so whoever picks up
                # the Work Order doesn't have to retype context
                # already recorded at estimate time — still fully
                # editable afterward via WorkOrder's own PUT endpoint,
                # this is just a helpful starting point, not a link
                # that stays synced.
                notes=self.diagnosis_notes,
                # Chris's explicit call, 31 Jul: carry forward
                # automatically, no re-entry — this was already
                # captured and validated once at estimate time.
                odometer_km_intake=self.odometer_km_intake,
            )
            for line in self.line_items.all():
                if line.kind == "labor":
                    WorkOrderJobLine.objects.create(
                        organization=self.organization, work_order=work_order,
                        description=line.description,
                        # 19 Oct 2026 (Phase 21, Task 21.2) -- the link the
                        # invoice uses to find this line's agreed price.
                        estimate_line_item=line,
                        # 21 Oct 2026 (Phase 21, Task 21.4) -- which Daftar
                        # Jasa item it is, if it was picked from the list.
                        service_item_id=line.service_item_id,
                    )
                elif line.kind == "part" and line.part_id:
                    WorkOrderMaterialLine.objects.create(
                        organization=self.organization, work_order=work_order,
                        part=line.part, quantity=line.quantity,
                        # 27 Dec 2026 -- the same link for parts: the agreed
                        # price reaches the invoice.
                        estimate_line_item=line,
                    )
            self.status = "APPROVED"
            self.work_order = work_order
            self.save(update_fields=["status", "work_order", "updated_at"])

            # D1 (Surat Keluar), Chris's own confirmed trigger, 6 Aug
            # — an approved Estimate is the real, official moment a
            # document goes out authorizing the work. Same
            # transaction as everything above: a failure here rolls
            # back the WorkOrder too, rather than leaving an approved
            # Estimate with no corresponding letter. Silently skipped
            # if the org has no invoice_code configured yet, rather
            # than blocking Estimate approval entirely over a
            # Settings gap unrelated to the estimate itself — real
            # invoice creation already has its own hard block for
            # this (see Invoice.save()), so nothing about billing
            # integrity depends on this letter existing.
            if self.organization.invoice_code:
                OutgoingLetter.objects.create(
                    organization=self.organization, source="ESTIMATE_APPROVAL", estimate=self,
                    recipient=self.vehicle.customer.name,
                    subject=f"Persetujuan Estimasi {self.number} — {self.vehicle.plate_number}",
                    created_by=approved_by,
                )

        return work_order

    @locks_row("status")
    def reject(self, reason="OTHER", notes=""):
        if self.status != "PENDING":
            raise ValueError("Hanya estimasi yang masih menunggu persetujuan yang bisa ditolak.")
        self.status = "REJECTED"
        self.rejection_reason = reason
        self.rejection_notes = notes
        self.save(update_fields=["status", "rejection_reason", "rejection_notes", "updated_at"])


class EstimateLineItem(TenantScopedModel):
    """
    One proposed charge — part or labor, mirroring InvoiceLineItem's
    own kind/description/quantity/unit_price shape for a consistent
    rendering story across the two models. Deliberately no stock
    interaction of any kind here — see the module docstring.
    """
    KIND_CHOICES = [
        ("part",  "Part"),
        ("labor", "Jasa"),
    ]

    id         = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    estimate   = models.ForeignKey(Estimate, on_delete=models.CASCADE, related_name="line_items", verbose_name="Estimasi")
    kind       = models.CharField(max_length=10, choices=KIND_CHOICES, verbose_name="Jenis")
    description = models.CharField(max_length=255, verbose_name="Deskripsi")
    quantity    = models.DecimalField(max_digits=10, decimal_places=2, default=1, verbose_name="Jumlah")
    unit_price  = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Harga Satuan")
    part = models.ForeignKey(
        Part, on_delete=models.PROTECT, null=True, blank=True,
        related_name="estimate_line_items", verbose_name="Part",
    )
    # 21 Oct 2026 (Phase 21, Task 21.4) — the Daftar Jasa item a jasa line
    # was picked from, if any (free-text jasa stays allowed — Chris, 21 Oct).
    # The PRICE is never read from here: unit_price above is what was quoted
    # and stays frozen (Principle #15). Carried onto the WO job line by
    # approve(). SET_NULL: a jasa is normally retired, never deleted.
    service_item = models.ForeignKey(
        "service.ServiceItem", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="estimate_line_items", verbose_name="Jasa (Daftar Jasa)",
    )
    # 27 Dec 2026 — the price list on the day this line was made: for the
    # estimate's price group, and Reguler. Set by save(), never by a client.
    # Null for jasa typed by hand and for lines older than this.
    list_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, editable=False, verbose_name="Harga Golongan",
    )
    regular_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, editable=False, verbose_name="Harga Reguler",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Estimate Line Item"
        verbose_name_plural  = "Estimate Line Items"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.description} × {self.quantity}"

    def _resolve_organization(self):
        return self.estimate.organization

    def quoted(self):
        """(list price, Reguler price) today, in the estimate's price group."""
        from apps.service.pricing import quote
        return quote(
            vehicle=self.estimate.vehicle, group=self.estimate.price_group,
            part=self.part, service_item=self.service_item,
        )

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.list_price, self.regular_price = self.quoted()
        super().save(*args, **kwargs)

    @property
    def subtotal(self):
        return self.quantity * self.unit_price
