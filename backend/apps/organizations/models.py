# =============================================================================
# === backend/apps/organizations/models.py ===
# =============================================================================
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models


class Organization(models.Model):
    """
    One row per bengkel (shop) using Arthasee. Everything
    tenant-scoped ultimately traces back to one of these — this is
    the actual isolation boundary, not just a label.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name       = models.CharField(max_length=200, verbose_name="Nama Bengkel")
    plan       = models.CharField(max_length=50, default="free", verbose_name="Paket")
    is_active  = models.BooleanField(default=True, verbose_name="Aktif")
    invoice_code = models.CharField(
        max_length=10, blank=True, default="", verbose_name="Kode Invoice",
        help_text=(
            "Kode singkat untuk penomoran invoice, mis. 'AM' untuk Arya Motor "
            "(menghasilkan INV/REG/AM/0001/2026). Diisi otomatis dari nama "
            "bengkel saat pendaftaran (lihat Organization.save() /"
            "_generate_invoice_code() di bawah) — pemilik bisa mengubahnya "
            "kapan saja di Pengaturan Bengkel."
        ),
    )
    daily_appointment_capacity = models.PositiveIntegerField(
        default=4, verbose_name="Kapasitas Janji Temu Harian",
        help_text=(
            "Made's own confirmed number, 19 Aug — jumlah maksimum janji "
            "temu online per hari, mencerminkan ketersediaan mekanik nyata "
            "yang berubah-ubah, bukan kapasitas fisik bengkel (Arthasee "
            "tidak melacak jadwal mekanik per hari). Bisa diubah kapan saja "
            "di Pengaturan Bengkel."
        ),
    )
    # 9 Sep 2026 — Phase 18, Task 18.6. Real, deliberate LOOSENING of
    # an existing, hardened invariant — AccountingPeriod.close()'s own
    # strict sequential-closing guard (added 4 Sep 2026, with its own
    # dedicated test class) — not a toggle added to something
    # previously unconstrained. default=True is non-negotiable: every
    # existing organization keeps today's exact behavior on the day
    # this ships. Same "real, owner-configurable business-rule field
    # sitting directly on Organization" precedent as
    # daily_appointment_capacity above — no dedicated settings model
    # exists anywhere in this codebase, confirmed by reading this
    # exact file before this field was added, not assumed.
    requires_sequential_period_closing = models.BooleanField(
        default=True, verbose_name="Wajib Tutup Buku Berurutan",
        help_text=(
            "Jika aktif (default), periode akuntansi harus ditutup secara "
            "berurutan — periode sebelumnya harus ditutup dulu sebelum "
            "periode berikutnya bisa ditutup. Nonaktifkan hanya jika bengkel "
            "benar-benar membutuhkan fleksibilitas menutup periode di luar "
            "urutan."
        ),
    )    
    # 29 Aug 2026 — real onboarding gate, Chris's own confirmed
    # design. blank=True, default="" — matches invoice_code's own
    # established convention exactly (an empty string, not NULL, as
    # the "no value" sentinel), not a new pattern for this model.
    # Both remain genuinely optional at the DB level — the ownership
    # gate that makes them de facto REQUIRED lives entirely in
    # OnboardingCompleteSerializer, not here (same "the model stays
    # defensive, the write path enforces the real business rule"
    # split already used throughout this codebase).
    phone   = models.CharField(max_length=30, blank=True, default="", verbose_name="Telepon Bengkel")
    address = models.TextField(blank=True, default="", verbose_name="Alamat Bengkel")
    # The real, explicit signal the mandatory first-login gate checks
    # directly — Chris's own confirmed call: far more reliable than
    # inferring "needs setup" from phone/address happening to be
    # empty, which would silently break the moment the real required-
    # fields list ever changes. Set exactly once, by
    # OnboardingCompleteSerializer, the one real place this ever
    # flips to True.
    onboarding_completed = models.BooleanField(default=False, verbose_name="Pengaturan Awal Selesai")
    # 6 Oct 2026 — Chris's own ask, illustrated with Arya Motor's real
    # letterhead. null=True/blank=True, same "genuinely optional at
    # the DB level" convention phone/address/invoice_code already
    # use — most existing organizations have no logo and that's a
    # completely normal, permanent state, not a "setup incomplete"
    # signal. Written only through OrganizationLogoView's own
    # dedicated multipart endpoint (views.py) — never through
    # OrganizationSettingsUpdateSerializer's plain JSON PATCH, same
    # "a real file doesn't mix with a JSON body" split already
    # established for SupplierInvoice.attachment.
    logo = models.ImageField(
        upload_to="organization_logos/%Y/%m/", null=True, blank=True,
        verbose_name="Logo Bengkel",
        help_text="Ditampilkan di Pengaturan Bengkel dan pada invoice PDF.",
    )
    # 12 Dec 2026 — Pengaturan -> Peringatan Stok. The number for each
    # stock-alert tier (Part.StockAlertLevel): a part in that tier shows
    # under "Stok Perlu Diisi" on Ringkasan when its stock is at or below
    # it. Defaults are Made's own numbers from his notes (Alternator at 0;
    # kanvas rem, master rem, wiper at 2; oli, filter oli, coolant, lampu
    # at 5). Decimal, like Part.current_stock — oli is counted in liters.
    # Same "owner-configurable rule sitting on Organization" precedent as
    # daily_appointment_capacity above. Read by apps/inventory/
    # stock_alerts.py.
    stock_alert_mahal = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Batas Peringatan — Mahal",
        help_text="Part bertingkat Mahal muncul di Stok Perlu Diisi saat stok ≤ angka ini.",
    )
    stock_alert_sedang = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("2"),
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Batas Peringatan — Sedang",
        help_text="Part bertingkat Sedang muncul di Stok Perlu Diisi saat stok ≤ angka ini.",
    )
    stock_alert_cepat_habis = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("5"),
        validators=[MinValueValidator(Decimal("0"))],
        verbose_name="Batas Peringatan — Cepat Habis",
        help_text="Part bertingkat Cepat Habis muncul di Stok Perlu Diisi saat stok ≤ angka ini.",
    )
    # 27 Dec 2026 — Pengaturan -> Golongan Harga: whether the Estimate page
    # shows which price group is used. The printed estimate never does.
    show_price_group = models.BooleanField(
        default=True, verbose_name="Tampilkan Golongan di Estimasi",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Organization"
        verbose_name_plural  = "Organizations"

    def __str__(self):
        return self.name

    # Real legal-entity prefixes recognized in Indonesian business
    # registration (CV, PT, UD) — deliberately NOT stripping generic
    # descriptive words like "Bengkel," which a real owner might
    # reasonably want reflected in their own generated code.
    _LEGAL_PREFIX_RE = re.compile(r"^\s*(CV|PT|UD)\.?\s+", re.IGNORECASE)

    def save(self, *args, **kwargs):
        # Chris's own explicit call, 5 Aug: registration stays
        # completely frictionless (name, email, password, shop name
        # only) — invoice_code never appears on the signup form at
        # all. A real fallback is auto-generated from the shop's own
        # name at creation time instead, so the system always has a
        # valid, usable code from the very first save — Made can
        # customize it any time afterward in a real Organization
        # Settings page. Only fires on CREATE, and only when nothing
        # was explicitly provided — never silently overwrites a real,
        # already-set or owner-customized code on a later save.
        if self._state.adding and not self.invoice_code:
            self.invoice_code = self._generate_invoice_code()
        super().save(*args, **kwargs)

    def _generate_invoice_code(self):
        """
        Real precedent for the algorithm itself, not an arbitrary
        choice: Arya Motor's own actual code, "AM", is exactly what
        this produces from "CV. Arya Motor" — strip the real
        Indonesian legal-entity prefix (CV/PT/UD), then initial the
        first few remaining significant words.

        Real, acknowledged tradeoff, not a silent landmine: two
        different shops with similar names COULD land on the same
        generated code (e.g. two "Motor Jaya"s both -> "MJ").
        invoice_code has no DB-level uniqueness constraint (see the
        field's own help_text) — this is a sensible fallback, not a
        hard guarantee, and it's editable in Settings at any time. A
        real global-uniqueness guarantee would need a cross-org
        registry, disproportionate for what this actually protects
        against (Invoice.save()'s own real concern is a MISSING code,
        not a rare shared one).
        """
        cleaned = self._LEGAL_PREFIX_RE.sub("", self.name or "").strip()
        words = re.findall(r"[A-Za-z]+", cleaned)
        if not words:
            return "ORG"
        if len(words) == 1:
            # A single-word name (or nothing left after stripping the
            # legal prefix) can't produce meaningful initials — the
            # first few letters of the word itself reads better than
            # a lone single character ("Arthasee" -> "ART", not "A").
            code = words[0][:3].upper()
        else:
            code = "".join(w[0] for w in words[:4]).upper()
        return code[:10] or "ORG"


class OrganizationMembership(models.Model):
    """
    Who belongs to which shop, and with what role. TenantScopedAPIView
    reads this directly (user.memberships.filter(is_active=True)) to
    resolve which organizations a request is allowed to touch — this
    table IS the access-control mechanism, not a convenience layer
    on top of one.
    """
    id           = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="memberships",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships",
    )
    role       = models.CharField(max_length=50, default="member", verbose_name="Peran")
    is_active  = models.BooleanField(default=True, verbose_name="Aktif")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Organization Membership"
        verbose_name_plural  = "Organization Memberships"
        unique_together      = [("organization", "user")]

    def __str__(self):
        return f"{self.user} @ {self.organization} ({self.role})"
