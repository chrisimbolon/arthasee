# =============================================================================
# === backend/apps/inventory/models.py ===
# =============================================================================
"""
Arthasee — Inventory

Split out of apps.service (where it originated in Sprint 1) into its
own app ahead of Sprint 2 — invoicing needs to reference Part
directly for line items, and keeping it inside apps.service would
mean invoicing importing from an unrelated domain's models, exactly
the cross-app coupling the organizations/service split otherwise
avoids.

Real production data already exists in these tables (Part rows,
stock counts, PartUsage history) — see this app's migrations/0001_
initial.py and apps/service/migrations/0004_... for how the move
happens without losing or recreating any of it: a migration-state
relabel plus a table rename, not a drop-and-recreate.

--- Sprint 7, Task 7.1: taxonomy + reorder cadence (Part, below) ---
Real requirements from Made's own handwritten meeting notes, 20 Aug
2026 — parts are genuinely different depending on type: a spare part
is vehicle-brand-specific (a Toyota spark plug won't fit a Honda), a
fluid is fluid-brand-specific but universal across vehicle brands
(Castrol works in any engine). reorder_cadence reflects real,
different restocking behavior per part class — an expensive,
low-turnover sensor is deliberately kept at zero stock and bought
same-day (HARIAN), while oli/kain/lampu get checked monthly.

--- Sprint 7, guided Stock Opname (bottom of this file) ---
StockOpnameSequence / StockOpnameSession / StockOpnameLineItem — a
real, guided physical stock count. See StockOpnameSession's own
docstring for the scoped-session design and the complete() method's
own docstring for how a variance becomes both a real stock correction
AND a real, netted GL posting.

--- cost_price (added here): real ledger-consistency fix ---
Real bug found live, 24 Aug 2026: GoodsReceived debits Account 1301
at real cost (GRN's own unit_cost), but PartConsumed was crediting
the SAME account using Part.unit_price — the SELLING price. 1301's
own real GL balance was silently internally inconsistent the whole
time this system has been live. cost_price is the fix's foundation:
one real, system-maintained "last cost" field on Part itself,
updated automatically by GoodsReceivedNoteLineItem.save() every time
stock is received (see that file's own updated docstring), and
consumed by WorkOrderMaterialLine.save() instead of unit_price (see
that file's own updated docstring) — closing the loop so both the
debit AND the credit side of 1301 finally use the same real basis.

Made's own confirmed call: "Last Cost," not a full Weighted Average
Cost engine — simple, predictable, no WAC math running on every
partial GRN. Read-only from the API's own PartSerializer — same
"system-derived, never manually entered" treatment already given to
current_stock, since a hand-typed cost_price would immediately
diverge from the real GRN history this whole fix depends on.

--- stock_alert_level (12 Dec 2026): "Stok Perlu Diisi" ---
From Made's notes: an expensive part (Alternator) needs restocking when it
runs out, a mid-priced one (kanvas rem, master rem, wiper) at 2 left, a
fast-moving one (oli, filter oli, coolant, lampu) at 5 left. Each part picks
a tier; the shop sets each tier's number once (Organization.stock_alert_*).
"Atur sendiri" keeps a part's own minimum_stock, and is where every part
that existed before this field starts. The old "Frekuensi Harian never
alerts" rule is retired (Chris + Made, 12 Dec 2026): reorder_cadence only
says how often a part is checked now, never whether it alerts. The one rule
lives in apps/inventory/stock_alerts.py.
"""
import uuid
from decimal import Decimal

from apps.core.models import TenantScopedModel, locks_row
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone


class Part(TenantScopedModel):
    """
    One catalog entry in a shop's parts inventory. Organization is
    set explicitly by the view at creation time — same pattern as
    Customer, since a Part doesn't derive its org from any other
    relation the way ServiceRecord derives its org from Vehicle.

    `current_stock` is denormalized, same philosophy as Vehicle's
    last_service_* fields: the true source of truth is the sum of
    every PartUsage (negative) and StockAdjustment (positive/
    negative) ever recorded against this Part, but reading that sum
    on every request would be needlessly expensive. Both PartUsage
    and StockAdjustment update this field atomically via
    `F("current_stock") ± quantity` on save — see below — so it's
    always correct without a recompute step.
    """

    class ItemType(models.TextChoices):
        SPARE_PART = "SPARE_PART", "Spare Part"
        FLUID      = "FLUID",      "Fluida"

    class VehicleBrand(models.TextChoices):
        TOYOTA     = "TOYOTA",     "Toyota"
        HONDA      = "HONDA",      "Honda"
        DAIHATSU   = "DAIHATSU",   "Daihatsu"
        SUZUKI     = "SUZUKI",     "Suzuki"
        MITSUBISHI = "MITSUBISHI", "Mitsubishi"

    class FluidBrand(models.TextChoices):
        SHELL               = "SHELL",               "Shell"
        CASTROL             = "CASTROL",              "Castrol"
        REPSOL              = "REPSOL",                "Repsol"
        FASTRON             = "FASTRON",               "Fastron"
        PERTAMINA_MEDITRAN  = "PERTAMINA_MEDITRAN",    "Pertamina Meditran"

    class ViscosityGrade(models.TextChoices):
        ENGINE_10W40 = "10W-40",  "10W-40"
        ENGINE_5W30  = "5W-30",   "5W-30"
        GEAR_SAE90   = "SAE_90",  "Oli 90 (SAE 90)"
        GEAR_SAE140  = "SAE_140", "Oli 140 (SAE 140)"

    class ReorderCadence(models.TextChoices):
        HARIAN        = "HARIAN",        "Harian"
        MINGGUAN      = "MINGGUAN",      "Mingguan"
        BULANAN       = "BULANAN",       "Bulanan"
        TIGA_BULANAN  = "TIGA_BULANAN",  "3 Bulanan"

    class StockAlertLevel(models.TextChoices):
        # 12 Dec 2026 — the tier decides when a part shows under "Stok
        # Perlu Diisi". MAHAL/SEDANG/CEPAT_HABIS read their number from the
        # shop's settings (Organization.stock_alert_*); CUSTOM reads this
        # part's own minimum_stock; NOT_STOCKED never alerts.
        MAHAL        = "MAHAL",        "Mahal"
        SEDANG       = "SEDANG",       "Sedang"
        CEPAT_HABIS  = "CEPAT_HABIS",  "Cepat Habis"
        CUSTOM       = "CUSTOM",       "Atur sendiri"
        NOT_STOCKED  = "NOT_STOCKED",  "Tidak distok"

    id   =models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, verbose_name="Nama Part")
    sku  = models.CharField(
        max_length=50, blank=True, verbose_name="Kode/SKU",
        help_text="Opsional — kode internal bengkel untuk part ini, jika ada.",
    )
    # Decimal, not integer — oli (oil) is sold/consumed by the liter,
    # a genuinely fractional unit.
    unit = models.CharField(
        max_length=20, default="pcs", verbose_name="Satuan",
        help_text="pcs, liter, set, botol, dll.",
    )
    current_stock = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Stok Saat Ini",
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, verbose_name="Harga Satuan",
        help_text="Harga jual per satuan saat ini — perubahan di sini tidak mengubah riwayat pemakaian yang sudah tercatat.",
    )
    # Real ledger-consistency fix — see module docstring above for
    # the full incident this closes. "Last cost," Made's own
    # confirmed call: overwritten with the most recent
    # GoodsReceivedNoteLineItem.unit_cost every time this part is
    # actually received (see that model's own save()) — never a
    # running Weighted Average Cost. default=0 means "no real GRN
    # history yet for this part" — WorkOrderMaterialLine.save() treats
    # 0 the same as null and falls back to unit_price in that case
    # (Made's own confirmed "soft fallback," so a brand-new part can
    # still be consumed on a job before its first official GRN,
    # rather than blocking a mechanic mid-job). Read-only via the API
    # — see PartSerializer — same "system-derived, never hand-typed"
    # treatment as current_stock, since a manually-entered value here
    # would immediately drift from the real GRN history this field
    # exists to reflect.
    cost_price = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, verbose_name="Harga Beli (HPP)",
        help_text="Harga pokok (cost) terakhir dari GRN — diperbarui otomatis, tidak bisa diisi manual. 0 berarti part ini belum pernah menerima GRN.",
    )
    # Real per-part reorder threshold. Replaces what used to be a
    # single hardcoded global rule (PartListView.LOW_STOCK_THRESHOLD
    # = 5, applied identically to every part in every organization)
    # — a part used constantly (oli mesin) and a part rarely touched
    # (a specific sensor) genuinely need different thresholds, not
    # one shared magic number.
    #
    # default=0 means "no threshold configured — never flag this
    # part as low stock purely from its own threshold." A part
    # completely out of stock (current_stock <= 0) still surfaces
    # regardless of this setting, since "zero" needs no configuration
    # to be meaningful.
    #
    # 12 Dec 2026 — only read when stock_alert_level is CUSTOM ("Atur
    # sendiri"); the other tiers use the shop's own numbers. The old
    # HARIAN exception that used to sit here is retired — a part that
    # should never alert is now stock_alert_level=NOT_STOCKED.
    #
    # Every part that existed before this field shipped was
    # backfilled to 5 by this migration's own data step, preserving
    # today's exact alerting behavior for real, existing parts. Only
    # NEW parts created after this ships start at the quiet default
    # of 0 — see migrations/00XX_add_minimum_stock.py for exactly
    # how that split is achieved.
    minimum_stock = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, verbose_name="Stok Minimum",
        help_text="Dipakai bila Tingkat Peringatan = Atur sendiri: part muncul di Stok Perlu Diisi saat stok sama dengan atau di bawah angka ini. 0 berarti hanya saat stok habis.",
    )
    # 12 Dec 2026 — see StockAlertLevel above and apps/inventory/
    # stock_alerts.py. default=CUSTOM: every existing part keeps exactly
    # the minimum_stock it has today; Made moves parts into tiers from
    # the part form whenever he likes.
    stock_alert_level = models.CharField(
        max_length=20, choices=StockAlertLevel.choices, default=StockAlertLevel.CUSTOM,
        verbose_name="Tingkat Peringatan Stok",
        help_text="Kapan part ini muncul di Stok Perlu Diisi pada Ringkasan.",
    )
    # ── Sprint 7, Task 7.1: taxonomy ─────────────────────────────
    item_type = models.CharField(
        max_length=20, choices=ItemType.choices, default=ItemType.SPARE_PART,
        verbose_name="Jenis Item",
        help_text="Spare Part (spesifik per merk kendaraan) atau Fluida (universal lintas merk kendaraan).",
    )
    # 12 Dec 2026 — LEGACY. Superseded by PartFitment rows ("Cocok untuk
    # kendaraan", bottom of this file). Kept so nothing is lost: a part with
    # no fitment rows shows this brand as one brand-wide row, and the first
    # fitment save converts it and clears this field (apps/inventory/
    # fitment.py). The part form no longer edits it directly.
    vehicle_brand = models.CharField(
        max_length=30, choices=VehicleBrand.choices, blank=True, default="",
        verbose_name="Merk Kendaraan",
        help_text="Hanya berlaku untuk Spare Part — kosong berarti belum dikategorikan.",
    )
    fluid_brand = models.CharField(
        max_length=30, choices=FluidBrand.choices, blank=True, default="",
        verbose_name="Merk Fluida",
        help_text="Hanya berlaku untuk Fluida — kosong berarti belum dikategorikan.",
    )
    viscosity_grade = models.CharField(
        max_length=20, choices=ViscosityGrade.choices, blank=True, default="",
        verbose_name="Tingkat Kekentalan",
        help_text="Hanya berlaku untuk Fluida — kosong berarti belum dikategorikan.",
    )
    reorder_cadence = models.CharField(
        max_length=20, choices=ReorderCadence.choices, blank=True, default="",
        verbose_name="Frekuensi Pengecekan",
        help_text="Seberapa sering part ini ditinjau untuk pemesanan ulang. Kosong berarti belum dikategorikan.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Part"
        verbose_name_plural  = "Parts"
        ordering             = ["name"]

    def __str__(self):
        return f"{self.name} ({self.current_stock} {self.unit})"

    def clean(self):
        """
        The one real place the SPARE_PART/FLUID mutual-exclusivity
        invariant is enforced — Chris's own confirmed call. Only
        checks for the WRONG-type field being set; does not require
        the correct-type field to already be filled in (a part mid-
        creation, not yet fully categorized, is not itself invalid —
        matches the same "honest blank, not a guessed default" spirit
        as the Sprint 7 migration backfill for existing parts).
        """
        super().clean()
        errors = {}
        if self.item_type == self.ItemType.SPARE_PART:
            if self.fluid_brand:
                errors["fluid_brand"] = "Part bertipe Spare Part tidak boleh memiliki Merk Fluida."
            if self.viscosity_grade:
                errors["viscosity_grade"] = "Part bertipe Spare Part tidak boleh memiliki Tingkat Kekentalan."
        elif self.item_type == self.ItemType.FLUID:
            if self.vehicle_brand:
                errors["vehicle_brand"] = "Part bertipe Fluida tidak boleh memiliki Merk Kendaraan."
        if errors:
            raise ValidationError(errors)

    # 14 Sep 2026 — real, dedicated field-change history, same shape
    # as Customer.apply_edit()/CustomerFieldChange and Vehicle.
    # apply_edit()/VehicleFieldChange (apps.service) already
    # established.
    #
    # Real, deliberate scope: current_stock and cost_price are BOTH
    # excluded — both are already read-only at the serializer layer
    # (PartSerializer's own read_only_fields), for the exact same
    # real reasons noted there — current_stock only ever moves
    # through a real PartUsage/StockAdjustment, cost_price is
    # exclusively system-maintained from real GRN history. Neither
    # should ever reach apply_edit() at all in real usage (nothing
    # in this app's own real PUT path passes them), but they're left
    # out of FIELD_LABELS anyway as a real, structural guarantee —
    # not just an assumption about caller discipline.
    #
    # Six of the eleven trackable fields are real TextChoices fields
    # (item_type/vehicle_brand/fluid_brand/viscosity_grade/
    # reorder_cadence/stock_alert_level) — _display_value() resolves each to its real
    # human-readable label ("Spare Part", not "SPARE_PART") before
    # storage, same real treatment Customer.apply_edit() already
    # gives customer_type, just generalized across five fields
    # instead of one.
    FIELD_LABELS = {
        "name":             "Nama Part",
        "sku":              "Kode/SKU",
        "unit":             "Satuan",
        "unit_price":       "Harga Satuan",
        "minimum_stock":    "Stok Minimum",
        "stock_alert_level": "Tingkat Peringatan Stok",
        "item_type":        "Jenis Item",
        "vehicle_brand":    "Merk Kendaraan",
        "fluid_brand":      "Merk Fluida",
        "viscosity_grade":  "Tingkat Kekentalan",
        "reorder_cadence":  "Frekuensi Pengecekan",
    }

    # Maps a trackable choice field to the real TextChoices class
    # that already defines its own labels (Part's own inner classes,
    # defined above) — never a second, separately-maintained label
    # table that could drift from the real choices.
    _CHOICE_FIELDS = {
        "item_type":        "ItemType",
        "vehicle_brand":    "VehicleBrand",
        "fluid_brand":      "FluidBrand",
        "viscosity_grade":  "ViscosityGrade",
        "reorder_cadence":  "ReorderCadence",
        "stock_alert_level": "StockAlertLevel",
    }

    def _display_value(self, field_name, value):
        choice_attr = self._CHOICE_FIELDS.get(field_name)
        if choice_attr is not None:
            choices_class = getattr(self.__class__, choice_attr)
            return dict(choices_class.choices).get(value, value) or ""
        return str(value) if value not in (None, "") else ""

    def apply_edit(self, *, changed_by=None, **fields):
        """
        The one real edit path for Part — PartDetailView.put() is the
        only real caller. Same real diff logic as Customer.
        apply_edit()/Vehicle.apply_edit(): every field in `fields` is
        compared against the CURRENT real value before anything is
        written, only a genuine difference produces a
        PartFieldChange row, and a field never mentioned at all is
        left completely untouched.

        Part.clean()'s own SPARE_PART/FLUID mutual-exclusivity
        invariant is NOT re-checked here — PartSerializer.validate()
        already calls it, on a real merged transient instance, BEFORE
        serializer.is_valid() ever returns True — by the time this
        method runs, `fields` is already guaranteed structurally
        valid. Re-validating here would be a second copy of the same
        check, not a real additional guarantee.

        Raises ValueError for any field name outside FIELD_LABELS —
        same fail-loud discipline as Customer/Vehicle's own
        apply_edit().
        """
        changes = []
        for field_name, new_value in fields.items():
            if field_name not in self.FIELD_LABELS:
                raise ValueError(f"Field tidak dikenal: {field_name!r}.")
            old_value = getattr(self, field_name)
            if old_value != new_value:
                changes.append(PartFieldChange(
                    organization=self.organization, part=self,
                    field_name=field_name, field_label=self.FIELD_LABELS[field_name],
                    old_value=self._display_value(field_name, old_value),
                    new_value=self._display_value(field_name, new_value),
                    changed_by=changed_by,
                ))
                setattr(self, field_name, new_value)

        if changes:
            self.save()
            PartFieldChange.objects.bulk_create(changes)
        return self


class PartGroupPrice(TenantScopedModel):
    """
    27 Dec 2026 — this part's own selling price for one price group. No row =
    the part follows Reguler (Part.unit_price). Written only by
    group_prices.set_group_prices(), which also records the change.
    """
    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    part = models.ForeignKey(
        Part, on_delete=models.CASCADE, related_name="group_prices", verbose_name="Part",
    )
    price_group = models.ForeignKey(
        "service.PriceGroup", on_delete=models.PROTECT, related_name="part_prices",
        verbose_name="Golongan Harga",
    )
    price = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Harga")

    class Meta:
        verbose_name        = "Harga Part per Golongan"
        verbose_name_plural  = "Harga Part per Golongan"
        constraints = [
            models.UniqueConstraint(fields=["part", "price_group"], name="partgroupprice_one_per_group"),
        ]

    def __str__(self):
        return f"{self.part.name} — {self.price_group.name}: {self.price}"

    def _resolve_organization(self):
        return self.part.organization


class PartFieldChange(TenantScopedModel):
    """
    14 Sep 2026 — real, per-field audit trail for Part edits, same
    shape and same real reasoning as CustomerFieldChange/
    VehicleFieldChange (apps.service). Never itself editable after
    creation — see the Admin lockdown (admin.py), same "an editable
    audit trail is not a trustworthy audit trail" discipline as every
    other real audit-adjacent model in this codebase.
    """
    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    part = models.ForeignKey(
        Part, on_delete=models.CASCADE, related_name="field_changes",
        verbose_name="Part",
    )
    field_name  = models.CharField(max_length=50, verbose_name="Nama Field")
    field_label = models.CharField(max_length=100, verbose_name="Label Field")
    old_value   = models.TextField(blank=True, verbose_name="Nilai Lama")
    new_value   = models.TextField(blank=True, verbose_name="Nilai Baru")
    changed_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Diubah Oleh",
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Part Field Change"
        verbose_name_plural  = "Part Field Changes"
        ordering             = ["-changed_at"]

    def __str__(self):
        return f"{self.part.name} — {self.field_label}: {self.old_value!r} -> {self.new_value!r}"

    def _resolve_organization(self):
        return self.part.organization

class PartUsage(TenantScopedModel):
    """
    One line of "this Part was used on this ServiceRecord." Creating
    one atomically decrements Part.current_stock — the mechanism
    behind Made's own "G inventory 20−4=16" note.

    `service_record` is a cross-app FK (to apps.service.ServiceRecord)
    — referenced by string ("service.ServiceRecord") rather than a
    direct class import, standard Django practice for cross-app FKs
    that avoids any import-ordering questions between the two apps.

    `unit_price_at_time` is a deliberate snapshot, not a live
    reference to Part.unit_price — a price change next month must
    never silently rewrite the effective cost of a past service
    record. Same instinct as ServiceRecord being append-only: history
    should not move once written.
    """
    id             = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    service_record = models.ForeignKey(
        "service.ServiceRecord", on_delete=models.CASCADE, related_name="part_usages",
        verbose_name="Catatan Servis",
        # CASCADE (not PROTECT) is safe specifically because
        # ServiceRecord has no delete endpoint at all — there is
        # currently no code path that could ever cascade-delete a
        # PartUsage as a side effect. If a delete endpoint is ever
        # added to ServiceRecord, this decision needs revisiting.
    )
    part = models.ForeignKey(
        Part, on_delete=models.PROTECT, related_name="usages",
        verbose_name="Part",
        # PROTECT — same Principle 2 reasoning as everywhere else. A
        # Part that's never been used can be deleted freely; one with
        # real usage history cannot.
    )
    quantity = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Jumlah")
    unit_price_at_time = models.DecimalField(
        max_digits=12, decimal_places=2, verbose_name="Harga Saat Digunakan",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Part Usage"
        verbose_name_plural  = "Part Usages"
        ordering             = ["-created_at"]

    def __str__(self):
        return f"{self.part.name} × {self.quantity} — {self.service_record}"

    def _resolve_organization(self):
        return self.service_record.organization

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.unit_price_at_time:
            # 27 Dec 2026 — the price of this job's price group.
            from apps.service.pricing import job_group, part_price
            record = self.service_record
            self.unit_price_at_time = part_price(
                self.part, job_group(record.vehicle, getattr(record, "work_order", None)),
            )
        super().save(*args, **kwargs)
        if creating:
            # F() expression, not read-modify-write — avoids a race
            # condition if two mechanics log usage of the same part
            # at the same moment. Deliberately allowed to go negative
            # (see PartUsageSerializer.validate for why) rather than
            # hard-blocking here at the model layer.
            Part.objects.filter(pk=self.part_id).update(
                current_stock=models.F("current_stock") - self.quantity
            )


class StockAdjustment(TenantScopedModel):
    """
    Every non-usage change to a Part's stock — restocking after a
    purchase, correcting a miscount, writing off damaged/lost stock.
    Without this, current_stock could only ever go down after a
    Part's initial creation value.

    "correction" (reason, below) is also now the exact mechanism
    Sprint 7's Stock Opname uses to apply a physical count back onto
    Part.current_stock — see StockOpnameSession.complete(), which
    creates one of these per part with a nonzero variance, reusing
    this same proven F()-based update rather than a second, parallel
    stock-mutation path.
    """
    REASON_CHOICES = [
        ("restock",    "Restock / Pembelian"),
        ("correction", "Koreksi Stok"),
        ("damage",     "Rusak / Hilang"),
        ("work_order_cancelled", "Pembatalan Work Order"),
        ("customer_cancelled_part", "Part Dibatalkan Pelanggan"),
        ("purchase_return", "Retur Pembelian"),
        ("opening_balance", "Saldo Awal"),
        # 22 Oct 2026 (Phase 21, Task C2) -- "Dikembalikan ke stok" on a draft invoice.
        ("invoice_part_returned", "Retur dari Invoice Draf"),
    ]

    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    part = models.ForeignKey(
        Part, on_delete=models.PROTECT, related_name="adjustments",
        verbose_name="Part",
    )
    quantity_change = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Perubahan Jumlah")
    reason = models.CharField(max_length=30, choices=REASON_CHOICES, default="restock", verbose_name="Alasan")
    notes  = models.TextField(blank=True, verbose_name="Catatan")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Stock Adjustment"
        verbose_name_plural  = "Stock Adjustments"
        ordering             = ["-created_at"]

    def __str__(self):
        sign = "+" if self.quantity_change >= 0 else ""
        return f"{self.part.name} {sign}{self.quantity_change} ({self.get_reason_display()})"

    def _resolve_organization(self):
        return self.part.organization

    def save(self, *args, **kwargs):
        creating = self._state.adding
        super().save(*args, **kwargs)
        if creating:
            Part.objects.filter(pk=self.part_id).update(
                current_stock=models.F("current_stock") + self.quantity_change
            )


class StockOpnameSequence(TenantScopedModel):
    """Mirrors PurchaseOrderSequence / PurchaseReturnSequence exactly."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Stock Opname Sequence"
        verbose_name_plural  = "Stock Opname Sequences"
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


class StockOpnameSession(TenantScopedModel):
    """
    Sprint 7, Task 7.3 — a real, guided physical stock count.

    Deliberately SCOPED, not organization-wide by default — Chris and
    Made's own confirmed call: start_session(part_ids=[...]) counts
    only a caller-chosen subset (e.g. "today's Bulanan parts"),
    matching the whole point of the Task 7.1 reorder-cadence tiers —
    forcing a full-catalog recount every time would defeat them.

    system_stock_at_time (on StockOpnameLineItem, below) is frozen
    per-line at session START, not at completion — an unrelated stock
    movement mid-session (a work order consuming a part while the
    count is still in progress) must never corrupt the variance this
    session is measuring. Same "capture once, don't recompute from a
    shifting database" discipline as GoodsReceived's own amount and
    PurchaseReturned's own debit_account_code.
    """
    class Status(models.TextChoices):
        DRAFT     = "DRAFT", "Draft"
        COMPLETED = "COMPLETED", "Selesai"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number          = models.CharField(max_length=30, editable=False, verbose_name="Nomor Opname")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.DRAFT, verbose_name="Status",
    )
    completed_at = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Selesai")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)  # real, evolving status — like PurchaseOrder, unlike a frozen document

    class Meta:
        verbose_name        = "Stock Opname Session"
        verbose_name_plural  = "Stock Opname Sessions"
        ordering             = ["-created_at"]
        unique_together      = [("organization", "number")]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            self.sequence_number = StockOpnameSequence.next_number(self.organization)
            self.number = f"SO/{self.sequence_number:05d}"
        super().save(*args, **kwargs)

    @classmethod
    def start_session(cls, *, organization, part_ids, created_by=None):
        """
        The one real entry point. part_ids must be non-empty — an
        opname covering zero parts isn't a real session.

        system_stock_at_time is captured from each Part's CURRENT
        current_stock, right now, inside this same transaction — the
        point-in-time snapshot the whole variance calculation is
        measured against.
        """
        if not part_ids:
            raise ValueError("Stock Opname harus mencakup minimal satu part.")

        with transaction.atomic():
            session = cls.objects.create(organization=organization, created_by=created_by)
            parts = list(Part.objects.filter(organization=organization, id__in=part_ids))
            found_ids = {str(p.id) for p in parts}
            missing = {str(pid) for pid in part_ids} - found_ids
            if missing:
                raise ValueError(f"Part tidak ditemukan: {', '.join(sorted(missing))}")

            StockOpnameLineItem.objects.bulk_create([
                StockOpnameLineItem(
                    organization=organization, session=session, part=part,
                    system_stock_at_time=part.current_stock,
                )
                for part in parts
            ])
        return session

    @locks_row("status")
    def complete(self):
        """
        Computes variance per line, corrects Part.current_stock via a
        real StockAdjustment per part with a nonzero variance (same
        proven F()-based mechanism PurchaseReturnLineItem already
        uses), and — ONLY if the netted totals aren't both zero —
        publishes StockOpnameCompleted. A session where every counted
        part matched exactly is a real, valid outcome:
        Part.current_stock needed no correction, and nothing gets
        posted to the ledger — not an empty balanced entry, no entry
        at all.

        Requires every line in THIS session to have a real
        physical_count already recorded — a partially-counted session
        cannot be completed, since an uncounted line has no honest
        variance to measure (genuinely unknown, not "zero").

        6 Sep 2026 — real, synchronous period-lock guard added
        (Sansan's own "period-closed inventory edit" question, Q37),
        not a live incident: this method's real stock-quantity
        change (StockAdjustment, below) commits SYNCHRONOUSLY, but
        StockOpnameCompleted's own GL posting only happens
        ASYNCHRONOUSLY, after commit — without a synchronous check
        here, completing a session against an already-closed period
        would permanently change Part.current_stock for real while
        the GL posting silently failed in the background. See the
        real check itself, right after entering transaction.atomic()
        below, for the full reasoning.

        Valuation basis for the event's Rupiah totals is
        Part.cost_price ("Last Cost"), falling back to Part.unit_price
        only when cost_price is still 0 (no real GRN history yet for
        this part — the same established meaning that value already
        has, same soft-fallback discipline WorkOrderMaterialLine.
        save() applies for the identical reason: a brand-new part
        consumed before its first official GRN must not be blocked
        or silently valued at zero).

        6 Sep 2026 — real fix, found via a design-review trace, not
        a live incident: this used to be Part.unit_price
        unconditionally, which meant a stock-opname correction posted
        SELLING-price money directly into Account 1301 (Inventory) —
        the same account GoodsReceived/PartConsumed correctly
        denominate in COST. A real posting defect, not just a
        reporting imprecision — the ledger's own cost basis for 1301
        was being silently contaminated by retail figures.

        Honest, known divergence this fix creates, not resolved here:
        apps.inventory.reports.stock_summary() was NOT reviewed or
        changed as part of this fix — if it still values on-hand
        stock at unit_price (this docstring's own prior framing
        called that "Roadmap Open Decision #5's known, accepted
        gap"), that report and this GL posting now deliberately use
        DIFFERENT bases for genuinely different questions:
        stock_summary() likely still answers "what is this stock
        worth at retail," while the GL correctly answers "what did
        this stock actually cost." Worth a deliberate, direct look at
        that function before assuming it needs the same change — a
        report showing retail value may be exactly what's wanted
        there, unlike a GL posting, which must always be cost.
        """
        if self.status == self.Status.COMPLETED:
            raise ValueError("Sesi Stock Opname ini sudah diselesaikan.")

        lines = list(self.line_items.select_related("part"))
        uncounted = [line for line in lines if line.physical_count is None]
        if uncounted:
            raise ValueError(
                f"{len(uncounted)} part dalam sesi ini belum dihitung — "
                f"semua part harus dihitung sebelum sesi diselesaikan."
            )

        with transaction.atomic():
            # 6 Sep 2026 — real, synchronous guard, found via a
            # design-review trace (Sansan's own "period-closed
            # inventory edit" question, Q37), not a live incident.
            # The real stock quantity change (StockAdjustment, below)
            # commits SYNCHRONOUSLY, inside this same transaction —
            # but the resulting StockOpnameCompleted event's own GL
            # posting only happens ASYNCHRONOUSLY, after commit
            # (transaction.on_commit(), the same deferred-dispatch
            # pattern this whole event system always uses). Without
            # this check, completing a session against an already-
            # closed period would still successfully change Part.
            # current_stock for real — permanently, with no way to
            # roll it back afterward — while the GL posting silently
            # failed in the background (a FAILED Outbox row nobody
            # may ever notice). Same architectural gap already found
            # and fixed for Payment.record()/SupplierPayment.record()
            # elsewhere in this codebase — checked HERE, synchronously,
            # before any real write happens, matching the exact
            # discipline Asset.record()/SupplierPayment.record()
            # already established. Checks against TODAY's real local
            # date — StockOpnameCompleted carries no transaction_date
            # of its own, so journal_generator.post_for_event() would
            # fall back to occurred_at anyway, which for this
            # synchronous action is effectively "right now." Local
            # import — cross-app dependency, same established
            # convention as this method's own default_bus/
            # StockOpnameCompleted imports below.
            from apps.accounting.models import AccountingPeriod
            posting_date = timezone.localtime(timezone.now()).date()
            AccountingPeriod.assert_open_for_posting(self.organization, posting_date)

            shortage_amount = Decimal("0")
            surplus_amount  = Decimal("0")

            for line in lines:
                variance_qty = line.physical_count - line.system_stock_at_time
                if variance_qty == 0:
                    continue

                # Real fix — see this method's own docstring above
                # for the full incident. cost_price is the correct
                # basis for a GL-facing posting; unit_price is only
                # ever a fallback for a part with no real cost basis
                # yet (cost_price == 0), never the default.
                effective_cost = (
                    line.part.cost_price if line.part.cost_price > Decimal("0")
                    else line.part.unit_price
                )
                variance_value = abs(variance_qty) * effective_cost
                if variance_qty < 0:
                    shortage_amount += variance_value
                else:
                    surplus_amount += variance_value

                StockAdjustment.objects.create(
                    organization=self.organization, part=line.part,
                    quantity_change=variance_qty, reason="correction",
                    notes=(
                        f"Stock Opname {self.number} — sistem: "
                        f"{line.system_stock_at_time}, fisik: {line.physical_count}"
                    ),
                    created_by=self.created_by,
                )

            self.status = self.Status.COMPLETED
            self.completed_at = timezone.now()
            self.save(update_fields=["status", "completed_at", "updated_at"])

            if shortage_amount > 0 or surplus_amount > 0:
                from apps.core.events.bus import default_bus
                from apps.inventory.events import StockOpnameCompleted
                default_bus.publish(StockOpnameCompleted(
                    organization_id=self.organization.id,
                    stock_opname_session_id=self.id,
                    shortage_amount=shortage_amount,
                    surplus_amount=surplus_amount,
                    line_item_count=len(lines),
                ))

        return self


class StockOpnameLineItem(TenantScopedModel):
    """
    One part being counted in one StockOpnameSession.
    system_stock_at_time is a frozen snapshot (see StockOpnameSession
    docstring); physical_count starts null — genuinely uncounted, not
    defaulted to 0, since 0 would be indistinguishable from "we
    counted it and found nothing."
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        StockOpnameSession, on_delete=models.CASCADE, related_name="line_items",
        verbose_name="Sesi Stock Opname",
    )
    part = models.ForeignKey(
        Part, on_delete=models.PROTECT, related_name="stock_opname_lines",
        verbose_name="Part",
    )
    system_stock_at_time = models.DecimalField(
        max_digits=10, decimal_places=2, verbose_name="Stok Sistem Saat Mulai",
    )
    physical_count = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name="Hasil Hitung Fisik",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Stock Opname Line Item"
        verbose_name_plural  = "Stock Opname Line Items"
        ordering             = ["created_at"]
        unique_together      = [("session", "part")]

    def __str__(self):
        return f"{self.part.name} — {self.session.number}"

    def _resolve_organization(self):
        return self.session.organization

    @property
    def variance(self):
        if self.physical_count is None:
            return None
        return self.physical_count - self.system_stock_at_time

    def record_count(self, physical_count):
        """
        The one real mutation point for entering a count — used by
        the PATCH endpoint. Blocked once the parent session is
        already COMPLETED, same "frozen once real" discipline as
        every other finalized document in this codebase.
        """
        with transaction.atomic():
            self.session.lock_row("status")
            if self.session.status == StockOpnameSession.Status.COMPLETED:
                raise ValueError("Sesi Stock Opname ini sudah diselesaikan — hasil hitung tidak bisa diubah.")
            self.physical_count = physical_count
            self.save(update_fields=["physical_count", "updated_at"])


# =============================================================================
# 12 Dec 2026 — part fitment ("Cocok untuk kendaraan"), from Pak Made's notes:
# brand -> model (Yaris, Avanza, Rush, Innova...) -> production years, set
# when adding a part and shown when receiving it through a PO. The brand and
# model list is apps/inventory/vehicle_catalog.py; the rules for reading and
# writing fitment are apps/inventory/fitment.py.
# =============================================================================

class VehicleModel(TenantScopedModel):
    """
    A model one shop added because the shared list (vehicle_catalog.MODELS)
    does not have it yet — "+ Model baru" in the part form. Shown next to the
    shared models, for this shop only. `brand` is a vehicle_catalog.BRANDS
    code; no `choices=` so the brand list can grow without a migration.
    """
    id    = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.CharField(max_length=30, verbose_name="Merek")
    name  = models.CharField(max_length=60, verbose_name="Model")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Model Kendaraan (bengkel)"
        verbose_name_plural  = "Model Kendaraan (bengkel)"
        ordering             = ["brand", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "brand", "name"],
                name="vehiclemodel_unique_per_shop_brand_name",
            ),
        ]

    def __str__(self):
        return f"{self.brand} {self.name}"


class PartFitment(TenantScopedModel):
    """
    One "Cocok untuk kendaraan" row of a spare part: a brand, optionally one
    model of it ("" = every model of the brand), optionally a production-
    year range (either end may be open: "2018–" = 2018 onwards). A part can
    have many rows (one kanvas rem fits Avanza, Rush and Xenia). Fluids have
    none — they fit every car.

    Rows are written only through fitment.replace_fitments(), which checks
    brand/model/years, removes duplicates, and records the change in
    Riwayat Perubahan, all in one transaction.
    """
    id    = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    part  = models.ForeignKey(
        Part, on_delete=models.CASCADE, related_name="fitments", verbose_name="Part",
    )
    brand = models.CharField(max_length=30, verbose_name="Merek")
    model = models.CharField(
        max_length=60, blank=True, default="", verbose_name="Model",
        help_text="Kosong berarti cocok untuk semua model merek ini.",
    )
    year_from = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Tahun Dari")
    year_to   = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Tahun Sampai")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Kecocokan Part"
        verbose_name_plural  = "Kecocokan Part"
        ordering             = ["brand", "model", "year_from", "year_to"]
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(year_from__isnull=True)
                    | models.Q(year_to__isnull=True)
                    | models.Q(year_from__lte=models.F("year_to"))
                ),
                name="partfitment_year_from_not_after_year_to",
            ),
        ]

    def __str__(self):
        return f"{self.part.name} — {self.brand} {self.model or '(semua model)'}"

    def _resolve_organization(self):
        return self.part.organization
