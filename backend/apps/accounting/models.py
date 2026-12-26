# =============================================================================
# === backend/apps/accounting/models.py ===
# =============================================================================
"""
Arthasee — Accounting

The multi-tenant ledger core (Roadmap v2.2, Phase 1). Every model
here follows the exact conventions already proven elsewhere in this
codebase — UUID primary keys, TenantScopedModel, a Sequence model +
select_for_update() for gap-free numbering (mirrors
apps.workorders.models.WorkOrderSequence exactly), PROTECT on any FK
whose target must never disappear out from under real history.

JournalEntry.post() is the single real write path for creating a
balanced journal entry — every Sprint 2 domain-event handler and the
future Phase 4 manual-adjustment endpoint both go through this,
never construct JournalEntry/JournalLine directly. This mirrors
WorkOrder.close()'s own shape: one method owns its own
transaction.atomic() block and raises BEFORE writing anything at all
if the entry wouldn't balance, rather than trusting every future
caller to get the arithmetic right individually.

Honest limitation, not a silent gap: the "sum(debits) == sum(credits)"
constraint is enforced at the APPLICATION layer (inside post()'s own
validation, before any row is written) rather than as a database
CHECK constraint — a check spanning multiple JournalLine rows isn't
expressible as a single-row Postgres CHECK constraint without a
trigger. JournalLine's own CheckConstraint below enforces the
narrower, single-row rule (exactly one of debit/credit set) at the DB
level; the cross-row balance rule is post()'s responsibility as the
sole write path. If direct-ORM-bypass ever becomes a real risk (e.g.
a future data-migration script constructing entries by hand), a
Postgres trigger would be the next layer of defense — not needed yet
since post() is genuinely the only way any calling code creates one.

3 Sep 2026 — Opening Balance onboarding, Sansan's own canonical
onboarding proposal, meticulously reviewed and revised before any
code was written (two real corrections made during that review, not
just implemented as originally pitched):
  1. Source.OPENING_BALANCE needs NO exclusion in Account.balance() —
     unlike PERIOD_CLOSING, every opening-balance line posts to a
     real Asset/Liability/Equity account, never Revenue/COGS/Expense,
     so it structurally cannot contaminate a P&L date-range query the
     way a closing entry can. Added purely for honest Jurnal-page
     labeling, same reason ASSET_ACQUISITION exists as its own value
     rather than reusing MANUAL.
  2. A legacy Fixed Asset entered at onboarding is NOT given its real
     original cost/acquisition_date/useful_life — DepreciationRun.
     execute()'s own entries_so_far logic would then depreciate it
     from zero, as if bought today, silently ignoring however much
     real wear it already has. Instead, OpeningBalanceAssetLine asks
     for current_book_value and remaining_useful_life_months, mapped
     onto Asset.cost/acquisition_date=session.start_date/
     useful_life_months — zero schema changes, and the existing
     no-proration rule does the right thing for free (the opening
     month itself gets no depreciation; straight-line depreciation of
     the REMAINING value begins cleanly the month after).

8 Sep 2026 — Granular Account Subtypes & Control-Account Enforcement,
following a direct review with a professional accountant (Aris —
Chris's brother) against a real, mature reference implementation.
Real, deliberate design, confirmed with Chris before writing this:
  1. `account_subtype` (21 granular values, matching the reference's
     own real taxonomy exactly) is ADDITIVE, not a replacement for
     the existing 6-bucket `account_type` — every report function in
     reports.py keeps reading `account_type` completely unchanged.
     When `account_subtype` is set, `account_type`/`normal_balance`
     are DERIVED from it automatically (save(), below) — matching
     the reference's own real UI behavior ("Ditentukan otomatis
     berdasarkan tipe akun sesuai standar akuntansi"), not two
     independently-settable fields that could drift apart.
     Deliberately left OPTIONAL at the model level (blank=True),
     unlike the reference's own required field — hundreds of existing
     tests across this whole codebase create Account rows with a
     manually-set account_type/normal_balance and no subtype at all;
     making it required would break every one of them for a cosmetic
     reason. New/updated accounts should set it; nothing forces
     migration of untouched historical test fixtures.
  2. `is_contra` — a real, explicit boolean, matching the reference's
     own "Akun Kontra" checkbox exactly. Flips the DERIVED
     normal_balance only; account_type itself never flips (a contra-
     asset is still an ASSET-type account, appearing in the Asset
     section of the Balance Sheet, just reducing rather than adding
     to the total — see Account.balance()'s own arithmetic, already
     correct for this via normal_balance alone). This is the real,
     general mechanism `1402` (Accumulated Depreciation) always
     needed and never had a name for — no special-casing anywhere
     else in this codebase now required for a future second contra
     account.
  3. `is_control_account` — a real, explicit boolean. Enforcement
     moved from a soft, view-layer WARNING (ManualJournalListCreate
     View.post()'s own old _CONTROL_ACCOUNT_CODES set) into a hard,
     engine-level BLOCK inside JournalEntry.post() itself — see that
     method's own updated docstring. Deliberately scoped to
     source == MANUAL only: DOMAIN_EVENT, OPENING_BALANCE,
     ASSET_ACQUISITION, PERIOD_CLOSING, and DEPRECIATION all touch
     control accounts legitimately, every single day, and must never
     be blocked by this guard.
  4. Opening Balance Equity plug — real, deliberate hybrid design,
     confirmed with Chris: JournalEntry.post() stays 100% strict, no
     hidden balancing anywhere inside the engine. OpeningBalanceSession
     itself is the ONE orchestration layer allowed to compute and
     append a real, visible plug line to a new account, 3002 (Ekuitas
     Saldo Awal) — but ONLY after a real pre-commit review endpoint
     (see views.py's new OpeningBalancePreviewView) has already shown
     the exact figure. See OpeningBalanceSession._build_line_specs(),
     .compute_variance(), and .post() below for the full mechanism.
"""
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from apps.core.models import TenantScopedModel
from django.db import IntegrityError, connection, models, transaction
from django.db.models import Sum

_UNSET = object()  # real sentinel — see Account.apply_edit()'s own docstring
                    # for why `parent` needs three states (untouched / clear /
                    # set), which plain `None` alone can't express.

class Account(TenantScopedModel):
    """
    One row per Chart-of-Accounts line, per Organization — see
    management/commands/seed_coa.py for the standard set every shop
    starts with (Roadmap v2.2 COA Blueprint). Shops can add their own
    beyond the standard set later; nothing here restricts that.

    9 Sep 2026 — Phase 17, Task 17.2. `parent` is DELIBERATELY pure
    presentation/organizational metadata — a real, confirmed design
    call, not a placeholder for a future rollup. Account.balance()
    and every report function in reports.py (trial_balance(),
    balance_sheet(), etc.) sum every individual Account row flatly
    by account_type/normal_balance, completely unchanged by this
    field's existence — a parent and its children are simply two
    (or more) independent rows in that same flat sum, mathematically
    identical to today's behavior for a shop that only ever posts at
    the child (till) level. This closes off the exact class of risk
    that produced the real, live contra-asset summation bug caught
    in balance_sheet() before it shipped (Phase 12) — a rollup here
    would mean re-deriving balance summation logic, which is
    precisely what that incident proved is easy to get wrong. If a
    real "parent + children combined total" need ever surfaces, it
    becomes its own new, separately-tested report function — never
    a change to Account.balance() or the two trusted, already-proven
    report functions (Open Decision #21).    
    """
    class AccountType(models.TextChoices):
        ASSET     = "ASSET", "Aset"
        LIABILITY = "LIABILITY", "Kewajiban"
        EQUITY    = "EQUITY", "Ekuitas"
        REVENUE   = "REVENUE", "Pendapatan"
        COGS      = "COGS", "Harga Pokok Penjualan"
        EXPENSE   = "EXPENSE", "Beban"

    class NormalBalance(models.TextChoices):
        DEBIT  = "DEBIT", "Debit"
        CREDIT = "CREDIT", "Kredit"

    class AccountSubtype(models.TextChoices):
        """
        8 Sep 2026 — the 21 granular subtypes, matching Aris's own
        real reference implementation exactly (verbatim labels, same
        order as that system's own "Daftar 21 tipe akun" list). This
        is the REAL classification a shop's own accountant thinks
        in — "Kas dan Setara Kas" vs "Piutang Lainnya" vs "Aset
        Tetap" — one level more specific than the 6-bucket
        AccountType this system already had, which only distinguishes
        Asset/Liability/Equity/Revenue/COGS/Expense.
        """
        KAS_SETARA_KAS            = "KAS_SETARA_KAS", "Kas dan Setara Kas"
        PIUTANG_USAHA              = "PIUTANG_USAHA", "Piutang Usaha"
        PIUTANG_LAINNYA            = "PIUTANG_LAINNYA", "Piutang Lainnya"
        PERSEDIAAN                 = "PERSEDIAAN", "Persediaan"
        BIAYA_DIBAYAR_DIMUKA       = "BIAYA_DIBAYAR_DIMUKA", "Biaya Dibayar Dimuka"
        ASET_TETAP                 = "ASET_TETAP", "Aset Tetap"
        ASET_TAKBERWUJUD           = "ASET_TAKBERWUJUD", "Aset Takberwujud"
        INVESTASI                  = "INVESTASI", "Investasi"
        ASET_LAINNYA               = "ASET_LAINNYA", "Aset Lainnya"
        UTANG_USAHA                = "UTANG_USAHA", "Utang Usaha"
        UTANG_LAINNYA              = "UTANG_LAINNYA", "Utang Lainnya"
        UTANG_PAJAK                = "UTANG_PAJAK", "Utang Pajak"
        LIABILITAS_KEUANGAN        = "LIABILITAS_KEUANGAN", "Liabilitas Keuangan"
        PENDAPATAN_DITERIMA_DIMUKA = "PENDAPATAN_DITERIMA_DIMUKA", "Pendapatan Diterima Dimuka"
        UTANG_JANGKA_PANJANG       = "UTANG_JANGKA_PANJANG", "Utang Jangka Panjang"
        EKUITAS                    = "EKUITAS", "Ekuitas"
        PENDAPATAN                 = "PENDAPATAN", "Pendapatan"
        PENDAPATAN_LAIN_LAIN       = "PENDAPATAN_LAIN_LAIN", "Pendapatan Lain-lain"
        BEBAN_POKOK_PENJUALAN      = "BEBAN_POKOK_PENJUALAN", "Beban Pokok Penjualan"
        BEBAN_USAHA                = "BEBAN_USAHA", "Beban Usaha"
        BEBAN_LAIN_LAIN            = "BEBAN_LAIN_LAIN", "Beban Lain-lain"

    SUBTYPE_CLASSIFICATION = {
        AccountSubtype.KAS_SETARA_KAS:            (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.PIUTANG_USAHA:              (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.PIUTANG_LAINNYA:            (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.PERSEDIAAN:                 (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.BIAYA_DIBAYAR_DIMUKA:       (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.ASET_TETAP:                 (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.ASET_TAKBERWUJUD:           (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.INVESTASI:                  (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.ASET_LAINNYA:               (AccountType.ASSET, NormalBalance.DEBIT),
        AccountSubtype.UTANG_USAHA:                (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.UTANG_LAINNYA:              (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.UTANG_PAJAK:                (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.LIABILITAS_KEUANGAN:        (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.PENDAPATAN_DITERIMA_DIMUKA: (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.UTANG_JANGKA_PANJANG:       (AccountType.LIABILITY, NormalBalance.CREDIT),
        AccountSubtype.EKUITAS:                    (AccountType.EQUITY, NormalBalance.CREDIT),
        AccountSubtype.PENDAPATAN:                 (AccountType.REVENUE, NormalBalance.CREDIT),
        AccountSubtype.PENDAPATAN_LAIN_LAIN:       (AccountType.REVENUE, NormalBalance.CREDIT),
        AccountSubtype.BEBAN_POKOK_PENJUALAN:      (AccountType.COGS, NormalBalance.DEBIT),
        AccountSubtype.BEBAN_USAHA:                (AccountType.EXPENSE, NormalBalance.DEBIT),
        AccountSubtype.BEBAN_LAIN_LAIN:            (AccountType.EXPENSE, NormalBalance.DEBIT),
    }

    # 9 Sep 2026 — Phase 18, Task 18.1. Derived, never a free
    # checkbox — same real reference-implementation precedent
    # (Aris's own system: "Sistem mengatur status ini otomatis").
    # Deliberately identical to the three codes already protected
    # since Phase 16 (JournalEntry.post()'s own hard control-account
    # block) — this removes the ability to set the flag independently
    # of a classification that already implies it, not a policy
    # change. PIUTANG_LAINNYA/UTANG_LAINNYA deliberately excluded —
    # no real subledger relationship exists for them yet.
    IS_CONTROL_SUBTYPES = frozenset({
        AccountSubtype.PIUTANG_USAHA,
        AccountSubtype.PERSEDIAAN,
        AccountSubtype.UTANG_USAHA,
    })

    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=10, verbose_name="Kode Akun")
    name = models.CharField(max_length=200, verbose_name="Nama Akun")
    account_type = models.CharField(
        max_length=20, choices=AccountType.choices, verbose_name="Tipe Akun",
    )
    normal_balance = models.CharField(
        max_length=10, choices=NormalBalance.choices, verbose_name="Saldo Normal",
    )
    account_subtype = models.CharField(
        max_length=40, choices=AccountSubtype.choices, blank=True, default="",
        verbose_name="Sub-Tipe Akun",
        help_text="Menentukan posisi akun di laporan keuangan secara otomatis "
                  "(mengisi Tipe Akun & Saldo Normal). Opsional untuk akun lama.",
    )
    is_contra = models.BooleanField(
        default=False, verbose_name="Akun Kontra",
        help_text="Akun kontra dikurangkan dari total, bukan ditambahkan — "
                  "contoh: Akumulasi Penyusutan, Cadangan Kerugian Piutang. "
                  "Membalik Saldo Normal yang diturunkan dari Sub-Tipe Akun.",
    )
    is_control_account = models.BooleanField(
        default=False, verbose_name="Akun Kontrol",
        help_text="Akun kontrol tidak dapat menerima entri jurnal manual — "
                  "saldonya harus selalu sama dengan total sub-ledger terkait "
                  "(mis. AR harus sama dengan total tagihan pelanggan).",
    )
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True,
        related_name="children", verbose_name="Sub-Akun Dari",
        help_text="Menjadikan akun ini sebagai sub-akun dari akun lain — "
                  "murni untuk pengelompokan tampilan (mis. beberapa Kas Kecil "
                  "di bawah satu Kas & Bank). TIDAK mempengaruhi Account.balance() "
                  "atau laporan mana pun — lihat class docstring Account di atas.",
    )    
    description = models.CharField(max_length=255, blank=True, verbose_name="Deskripsi")
    is_active  = models.BooleanField(default=True, verbose_name="Aktif")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Account"
        verbose_name_plural  = "Accounts"
        ordering             = ["code"]
        unique_together      = [("organization", "code")]

    def __str__(self):
        return f"{self.code} — {self.name}"

    def save(self, *args, **kwargs):
        """
        8 Sep 2026 — real derivation step, added for account_subtype.
        Only runs when account_subtype is actually set — an account
        with no subtype (every pre-existing row, and any future row
        that deliberately doesn't use this feature) passes through
        completely unchanged, preserving today's exact behavior. When
        a subtype IS set, account_type/normal_balance are ALWAYS
        overwritten from SUBTYPE_CLASSIFICATION — never independently
        trusted from whatever was passed in, matching the reference's
        own real UI ("Ditentukan otomatis... Pilih Tipe Akun terlebih
        dahulu"). is_contra flips normal_balance only, never
        account_type — see class docstring for why that's correct
        (a contra-asset is still an ASSET-type account).
        """
        if self.account_subtype:
            base_type, base_normal = self.SUBTYPE_CLASSIFICATION[self.account_subtype]
            self.account_type = base_type
            if self.is_contra:
                self.normal_balance = (
                    self.NormalBalance.CREDIT if base_normal == self.NormalBalance.DEBIT
                    else self.NormalBalance.DEBIT
                )
            else:
                self.normal_balance = base_normal
            # 9 Sep 2026 — Phase 18, Task 18.1. ALWAYS overwritten
            # whenever a subtype is set — never independently trusted
            # from whatever was passed in, same discipline as
            # account_type/normal_balance two lines above. An account
            # with no subtype (every pre-existing row with no subtype
            # at all) passes through completely unchanged, same as
            # today.
            self.is_control_account = self.account_subtype in self.IS_CONTROL_SUBTYPES
        super().save(*args, **kwargs)

    def balance(self, *, since=None, as_of=None, exclude_closing_entries=False) -> Decimal:
        qs = JournalLine.objects.filter(account=self)
        if since is not None:
            qs = qs.filter(journal_entry__posting_date__gte=since)
        if as_of is not None:
            qs = qs.filter(journal_entry__posting_date__lte=as_of)
        if exclude_closing_entries:
            qs = qs.exclude(journal_entry__source=JournalEntry.Source.PERIOD_CLOSING)
        totals = qs.aggregate(debit=Sum("debit_amount"), credit=Sum("credit_amount"))
        debit  = totals["debit"] or Decimal("0")
        credit = totals["credit"] or Decimal("0")
        if self.normal_balance == self.NormalBalance.DEBIT:
            return debit - credit
        return credit - debit

    @classmethod
    def resolve(cls, organization, code):
        try:
            return cls.objects.get(organization=organization, code=code)
        except cls.DoesNotExist as exc:
            raise ValueError(
                f"No Account with code={code!r} found for organization "
                f"{organization.name!r} — has the Chart of Accounts been "
                f"seeded (python manage.py seed_coa)?"
            ) from exc

    @classmethod
    def record(
        cls, *, organization, code, name, account_subtype,
        is_contra=False, description="", parent=None,
    ):
        """
        9 Sep 2026 — Phase 17, Task 17.1 (create), extended in Task
        17.2 with real `parent` support. The one real entry point for
        creating a CUSTOM Account via the live API
        (AccountListCreateView.post()). `seed_coa.py`'s own idempotent
        `get_or_create()` remains the separate, deliberate path for
        the standard COA at signup/backfill time — unchanged by this.

        `account_subtype` is REQUIRED here — `account_type`/
        `normal_balance`/`is_control_account` are never accepted as
        direct input at all, always derived server-side by `save()`
        (see Phase 16's own precedent, extended in Phase 18, Task
        18.1 to cover is_control_account too). `parent`, if given, is
        resolved against a real Account belonging to the SAME organization
         — never trusted as a bare cross-tenant UUID 
        (same tenant-isolation discipline as
        every other real FK resolution in this codebase, e.g.
        OpeningBalanceReceivableListCreateView's own Customer lookup).
        No cycle check is needed here — a brand-new account cannot
        already be an ancestor of anything, so setting its parent at
        creation time can never create a cycle. Cycle prevention only
        matters for `apply_edit()` below, where an EXISTING account's
        parent can be reassigned after the fact.
        """
        code = (code or "").strip()
        if not code:
            raise ValueError("Kode akun tidak boleh kosong.")
        name = (name or "").strip()
        if not name:
            raise ValueError("Nama akun tidak boleh kosong.")
        if account_subtype not in cls.SUBTYPE_CLASSIFICATION:
            raise ValueError(f"Sub-tipe akun tidak valid: {account_subtype!r}.")

        parent_account = None
        if parent is not None:
            parent_account = cls.objects.filter(organization=organization, pk=parent).first()
            if parent_account is None:
                raise ValueError("Akun induk (parent) tidak ditemukan untuk organisasi ini.")

        with transaction.atomic():
            if cls.objects.filter(organization=organization, code=code).exists():
                raise ValueError(f"Akun dengan kode {code!r} sudah ada untuk organisasi ini.")
            try:
                account = cls.objects.create(
                    organization=organization,
                    code=code,
                    name=name,
                    account_subtype=account_subtype,
                    is_contra=is_contra,
                    description=description,
                    parent=parent_account,
                )
            except IntegrityError:
                raise ValueError(f"Akun dengan kode {code!r} sudah ada untuk organisasi ini.")

        return account

    def _would_create_cycle(self, candidate_parent):
        """
        True if setting `candidate_parent` as this account's own
        parent would create a cycle in the hierarchy — i.e.
        candidate_parent IS this account, or candidate_parent is
        currently a DESCENDANT of this account. Walks UP from
        candidate_parent through its own real chain of parents,
        checking whether that chain ever reaches back to self — if it
        does, self is already an ancestor of candidate_parent, so
        making candidate_parent the new parent of self would close a
        loop (self -> candidate_parent -> ... -> self).

        Real, defensive hop limit (100) — should be genuinely
        unreachable given this exact guard is what prevents a cycle
        from ever being created in the first place, but a malformed
        or corrupted hierarchy must never hang a real request in an
        infinite loop. A real shop's own till hierarchy is expected
        to be 2-3 levels deep at most; 100 is a circuit breaker, not
        a realistic depth limit.
        """
        if candidate_parent.pk == self.pk:
            return True
        seen = {self.pk}
        node = candidate_parent
        hops = 0
        while node is not None:
            if node.pk in seen:
                return True
            seen.add(node.pk)
            node = node.parent
            hops += 1
            if hops > 100:
                raise ValueError(
                    "Struktur akun induk terlalu dalam atau tidak valid — "
                    "tidak bisa memverifikasi apakah perubahan ini aman."
                )
        return False

    def apply_edit(
        self, *, name=None, description=None, is_active=None,
        account_subtype=None, is_contra=None,
        parent=_UNSET,
    ):
        """
        9 Sep 2026 — Phase 17, Task 17.1 (base fields), extended in
        Task 17.2 with real `parent` reassignment. The one real path
        for editing an existing Account — called only from
        AccountDetailView.patch(). `code` is deliberately still not a
        parameter at all — immutable after creation.

        `parent` uses the module-level `_UNSET` sentinel as its
        default, not `None` — a genuine three-state field: omitted
        entirely (this call doesn't touch parent at all), explicitly
        `None` (clear it — this account becomes top-level), or a real
        Account id (reassign it). Plain `None` as the default
        couldn't distinguish "don't touch" from "clear" the way every
        other field here safely can, since every other field's
        "don't touch" state (`None`) is not itself a real, valid value
        a caller would ever intentionally set — `parent` is the one
        exception, since NULL is a genuine, meaningful state for it
        (top-level account).

        Real, deliberate split in what gets guarded and what doesn't:
        the classification guard below (account_subtype/is_contra vs.
        real posted history) is UNCHANGED from Task 17.1 and does NOT
        cover `parent` — reassigning a parent never touches
        Account.balance()'s own arithmetic for a single existing
        JournalLine (see this class's own docstring: parent is pure
        presentation metadata, zero rollup math anywhere). A real
        cycle check (`_would_create_cycle()` above) is the only real
        guard `parent` itself needs — a structural validity check,
        not a financial-integrity one.
        """
        classification_changed = (
            (account_subtype is not None and account_subtype != self.account_subtype)
            or (is_contra is not None and is_contra != self.is_contra)
        )
        if classification_changed and JournalLine.objects.filter(account=self).exists():
            raise ValueError(
                f"Akun {self.code} sudah memiliki riwayat transaksi terposting — "
                f"sub-tipe akun dan status akun kontra tidak bisa diubah lagi, "
                f"karena akan membalik interpretasi saldo dari transaksi yang "
                f"sudah ada. Buat akun baru jika klasifikasi yang benar berbeda."
            )

        if name is not None:
            stripped = name.strip()
            if not stripped:
                raise ValueError("Nama akun tidak boleh kosong.")
            self.name = stripped
        if description is not None:
            self.description = description
        if is_active is not None:
            self.is_active = is_active
        if account_subtype is not None:
            self.account_subtype = account_subtype
        if is_contra is not None:
            self.is_contra = is_contra

        if parent is not _UNSET:
            if parent is None:
                self.parent = None
            else:
                parent_account = Account.objects.filter(organization=self.organization, pk=parent).first()
                if parent_account is None:
                    raise ValueError("Akun induk (parent) tidak ditemukan untuk organisasi ini.")
                if self._would_create_cycle(parent_account):
                    raise ValueError(
                        f"Tidak bisa menjadikan {parent_account.code} sebagai induk dari "
                        f"{self.code} — akan membuat struktur akun melingkar (circular)."
                    )
                self.parent = parent_account

        self.save()
        return self        

class AccountingPeriod(TenantScopedModel):
    id         = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    year       = models.PositiveIntegerField(verbose_name="Tahun")
    month      = models.PositiveSmallIntegerField(verbose_name="Bulan")  # 1-12
    start_date = models.DateField(verbose_name="Tanggal Mulai")
    end_date   = models.DateField(verbose_name="Tanggal Selesai")
    is_closed  = models.BooleanField(default=False, verbose_name="Ditutup")
    is_locked  = models.BooleanField(default=False, verbose_name="Terkunci")
    closed_at   = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Ditutup")
    closed_by   = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="Ditutup Oleh",
    )
    reopened_at = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Dibuka Kembali")
    reopened_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="Dibuka Kembali Oleh",
    )    
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Accounting Period"
        verbose_name_plural  = "Accounting Periods"
        ordering             = ["-year", "-month"]
        unique_together      = [("organization", "year", "month")]
        constraints = [
            models.CheckConstraint(
                check=models.Q(end_date__gt=models.F("start_date")),
                name="accountingperiod_end_after_start",
            ),
            models.CheckConstraint(
                check=models.Q(month__gte=1, month__lte=12),
                name="accountingperiod_month_valid_range",
            ),
        ]

    def __str__(self):
        return f"{self.start_date} – {self.end_date} ({self.organization})"

    @property
    def is_open_for_posting(self) -> bool:
        return not (self.is_closed or self.is_locked)

    @classmethod
    def _covering(cls, organization, posting_date):
        """
        The period covering `posting_date`, read with a SHARED row lock
        (26 Dec 2026, Roadmap #15). None if there is no such period.

        FOR SHARE lets any number of postings into the same month run side
        by side, but makes them and close() wait for each other: close()
        can't start while one is halfway, and one that waited for close()
        sees the month as closed. Raw SQL because Django's
        select_for_update() only offers exclusive locks, which would queue
        every transaction in the shop behind the previous one. Outside a
        transaction it is an ordinary read.
        """
        table = connection.ops.quote_name(cls._meta.db_table)
        rows = cls.objects.raw(
            f"SELECT * FROM {table} WHERE organization_id = %s "
            f"AND start_date <= %s AND end_date >= %s FOR SHARE",
            [organization.pk, posting_date, posting_date],
        )
        return next(iter(rows), None)

    @classmethod
    def assert_open_for_posting(cls, organization, posting_date):
        period = cls._covering(organization, posting_date)
        if period is None:
            raise ValueError(
                f"Tidak ada periode akuntansi yang mencakup tanggal {posting_date} "
                f"untuk organisasi '{organization.name}'."
            )
        if not period.is_open_for_posting:
            state = "ditutup" if period.is_closed else "terkunci"
            raise ValueError(
                f"Periode akuntansi {period.start_date}–{period.end_date} sedang "
                f"{state} — tidak bisa melakukan transaksi baru untuk tanggal ini."
            )
        return period    

    def unposted_event_count(self) -> int:
        """
        26 Dec 2026 — events that belong in this month but have no journal
        yet: FAILED, or PENDING (committed, posting not finished). Each is
        dated the way journal_generator dates its journal: the frozen
        transaction_date if it has one, else the local day it happened.
        """
        from apps.accounting.periods import safe_local_date
        from apps.core.models import Outbox

        unposted = (
            Outbox.objects.filter(organization=self.organization)
            .exclude(status=Outbox.Status.PROCESSED)
            .values_list("payload", "occurred_at")
        )
        count = 0
        for payload, occurred_at in unposted:
            chosen = payload.get("transaction_date")
            day = date.fromisoformat(chosen) if chosen else safe_local_date(occurred_at)
            if self.start_date <= day <= self.end_date:
                count += 1
        return count

    def close(self, *, closed_by=None):
        """
        Closes this month for good: depreciation, then the closing entry
        into Retained Earnings, then is_closed.

        26 Dec 2026 (Roadmap #15) — two rules and a real lock, agreed with
        Chris:
          - only a month that has ended can be closed. Nobody can close
            early, the owner included, because a closed month can never be
            closed a second time;
          - not while the month has unposted events: once it is closed they
            could never be posted where they belong;
          - this row stays locked for the whole close, and everything that
            posts takes a shared lock on it (see _covering), so nothing
            slips in between adding up the month and closing it.
        """
        from apps.accounting.periods import safe_local_date
        from apps.accounting.reports import _period_totals
        from django.utils import timezone

        with transaction.atomic():
            # no_key is enough to wait for, and block, every FOR SHARE.
            locked = AccountingPeriod.objects.select_for_update(no_key=True).get(pk=self.pk)
            if locked.closed_at is not None:
                raise ValueError(
                    "Periode ini sudah pernah ditutup sebelumnya — tidak bisa ditutup "
                    "ulang, bahkan setelah dibuka kembali. Diperlukan penanganan manual "
                    "untuk koreksi lebih lanjut."
                )

            if safe_local_date(timezone.now()) <= self.end_date:
                first_day = self.end_date + timedelta(days=1)
                raise ValueError(
                    f"Periode {self.start_date}–{self.end_date} belum berakhir — "
                    f"baru bisa ditutup mulai {first_day}."
                )

            # 9 Sep 2026 — Phase 18, Task 18.6. Real, deliberate LOOSENING
            # of this exact guard (added 4 Sep 2026) — now conditional on
            # the organization's own requires_sequential_period_closing
            # flag (Organization model, apps.organizations). default=True
            # means every existing organization gets byte-identical
            # behavior to before this shipped; only an organization that
            # explicitly opts out via Pengaturan Bengkel can close periods
            # out of order. See that field's own docstring for the full
            # reasoning — sequential closing is a real, deliberate ERP-
            # level policy choice, not an accounting law, per Chris's own
            # confirmed call. Every OTHER guard in this method (the
            # closed_at check above, the permanent closed_at marker set
            # below) is completely unaffected by this flag — it only ever
            # relaxes the sequential-order check specifically.
            if self.organization.requires_sequential_period_closing:
                earlier_open_period = AccountingPeriod.objects.filter(
                    organization=self.organization, start_date__lt=self.start_date, is_closed=False,
                ).order_by("start_date").first()
                if earlier_open_period is not None:
                    raise ValueError(
                        f"Periode {earlier_open_period.start_date}–{earlier_open_period.end_date} "
                        f"masih belum ditutup — tutup periode-periode sebelumnya secara "
                        f"berurutan terlebih dahulu."
                    )

            unposted = self.unposted_event_count()
            if unposted:
                raise ValueError(
                    f"Ada {unposted} transaksi di periode ini yang belum masuk jurnal, "
                    f"jadi periode belum bisa ditutup. Buka Jurnal untuk melihat posting "
                    f"yang gagal, lalu hubungi admin Arthasee."
                )

            DepreciationRun.execute(organization=self.organization, accounting_period=self, run_by=closed_by)

            revenue_rows, total_revenue = _period_totals(
                self.organization, Account.AccountType.REVENUE, since=self.start_date, as_of=self.end_date,
            )
            cogs_rows, total_cogs = _period_totals(
                self.organization, Account.AccountType.COGS, since=self.start_date, as_of=self.end_date,
            )
            expense_rows, total_expenses = _period_totals(
                self.organization, Account.AccountType.EXPENSE, since=self.start_date, as_of=self.end_date,
            )
            net_income = total_revenue - total_cogs - total_expenses

            lines = []
            for row in revenue_rows:
                if row["amount"] != Decimal("0"):
                    lines.append({"account": Account.resolve(self.organization, row["code"]), "debit": row["amount"]})
            for row in cogs_rows + expense_rows:
                if row["amount"] != Decimal("0"):
                    lines.append({"account": Account.resolve(self.organization, row["code"]), "credit": row["amount"]})

            if net_income > Decimal("0"):
                retained_earnings_account = Account.resolve(
                    self.organization, AccountRoleMapping.resolve(self.organization, AccountRole.RETAINED_EARNINGS),
                )
                lines.append({"account": retained_earnings_account, "credit": net_income})
            elif net_income < Decimal("0"):
                retained_earnings_account = Account.resolve(
                    self.organization, AccountRoleMapping.resolve(self.organization, AccountRole.RETAINED_EARNINGS),
                )
                lines.append({"account": retained_earnings_account, "debit": -net_income})

            closing_entry = None
            if lines:
                closing_entry = JournalEntry.post(
                    organization=self.organization,
                    posting_date=self.end_date,
                    source=JournalEntry.Source.PERIOD_CLOSING,
                    memo=f"Penutupan periode {self.start_date}–{self.end_date}",
                    created_by=closed_by,
                    lines=lines,
                )
            self.is_closed = True
            self.closed_at = timezone.now()
            self.closed_by = closed_by
            self.save(update_fields=["is_closed", "closed_at", "closed_by"])

        return closing_entry, net_income


    def reopen(self, *, reopened_by=None):
        from django.utils import timezone

        if not self.is_closed:
            raise ValueError("Periode ini sedang tidak dalam status tertutup.")

        self.is_closed = False
        self.reopened_at = timezone.now()
        self.reopened_by = reopened_by
        self.save(update_fields=["is_closed", "reopened_at", "reopened_by"])

class JournalEntrySequence(TenantScopedModel):
    """One row per organization — mirrors WorkOrderSequence exactly."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Journal Entry Sequence"
        verbose_name_plural  = "Journal Entry Sequences"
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


class JournalEntry(TenantScopedModel):
    """
    One balanced double-entry posting. Never constructed directly —
    always via JournalEntry.post() (see module docstring above).
    """
    class Source(models.TextChoices):
        DOMAIN_EVENT   = "DOMAIN_EVENT", "Event Domain"
        MANUAL         = "MANUAL", "Jurnal Manual"
        PERIOD_CLOSING = "PERIOD_CLOSING", "Penutupan Periode"
        ASSET_ACQUISITION = "ASSET_ACQUISITION", "Perolehan Aset"
        DEPRECIATION = "DEPRECIATION", "Penyusutan Aset"
        OPENING_BALANCE = "OPENING_BALANCE", "Saldo Awal"
        # 9 Sep 2026 — Phase 18, Task 18.7. A manual closed-period
        # correction's reversal AND its new, corrected entry are both
        # tagged CORRECTION from creation — never inheriting the
        # original entry's own source (e.g. DOMAIN_EVENT), so a real
        # audit trail can tell "this was a normal automatic posting"
        # from "this was a deliberate, human-authored correction" at
        # a glance, without cross-referencing reverses/reversed_by.
        CORRECTION = "CORRECTION", "Koreksi Periode Tertutup"        

    class Status(models.TextChoices):
        PENDING   = "PENDING", "Menunggu"
        VALIDATED = "VALIDATED", "Tervalidasi"
        POSTED    = "POSTED", "Terposting"

    id              = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    entry_number    = models.CharField(max_length=30, editable=False, verbose_name="Nomor Jurnal")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    posting_date    = models.DateField(verbose_name="Tanggal Posting")
    accounting_period = models.ForeignKey(
        AccountingPeriod, on_delete=models.PROTECT, null=True, blank=True,
        related_name="journal_entries", verbose_name="Periode Akuntansi",
    )
    source     = models.CharField(max_length=20, choices=Source.choices, verbose_name="Sumber")
    event_type = models.CharField(max_length=100, blank=True, default="", verbose_name="Tipe Event")
    reference_event_id = models.UUIDField(null=True, blank=True, verbose_name="ID Event Rujukan")
    # 9 Sep 2026 — Phase 18, Task 18.3. Real, direct self-referential
    # link — same PROTECT-self-FK shape Account.parent already
    # established. Makes "show me the reversal for this entry" (and
    # the inverse, reversed_by) a trivial, direct query instead of
    # something that used to only be inferable by cross-referencing
    # reference_event_id against a cancelling event's own
    # issued_event_id (cancellations.py's own old approach) — which
    # never generalized to a manual correction with no backing event
    # at all. PROTECT: an entry that has already been reversed must
    # never be deleted out from under that real link.
    reverses = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True,
        related_name="reversed_by", verbose_name="Membalik Entri",
        help_text="Jika entri ini adalah pembalikan (reversal) dari entri lain, "
                  "merujuk ke entri asli tersebut.",
    )    
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.POSTED, verbose_name="Status",
    )
    memo = models.CharField(max_length=255, blank=True, verbose_name="Keterangan")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Dibuat Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Journal Entry"
        verbose_name_plural  = "Journal Entries"
        ordering             = ["-posting_date", "-sequence_number"]
        unique_together      = [("organization", "entry_number")]

    def __str__(self):
        return f"JRN-{self.entry_number} ({self.source})"

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.entry_number:
            self.sequence_number = JournalEntrySequence.next_number(self.organization)
            self.entry_number = f"{self.sequence_number:06d}"
        super().save(*args, **kwargs)

    @classmethod
    def post(
        cls, *, organization, posting_date, source, lines,
        memo="", event_type="", reference_event_id=None,
        created_by=None, accounting_period=None, reverses=None,
    ):
        """
        The one real entry point for creating a balanced journal
        entry. `lines` is a plain list of dicts:

            [{"account": <Account>, "debit": Decimal("0"), "credit": Decimal("0"), "description": ""}, ...]

        Validates BEFORE writing anything: at least two lines, total
        debit == total credit, non-zero total, exactly one side set
        per line, and — 8 Sep 2026 — that a MANUAL entry never
        touches a real control account. A JournalEntry with
        mismatched, malformed, or illegally-targeted lines must never
        be able to exist even transiently — same "guarantee your own
        atomicity, don't trust the caller" discipline as
        WorkOrder.close()/cancel().

        8 Sep 2026 — real control-account guard, promoted from a
        soft, view-layer WARNING (ManualJournalListCreateView.post()'s
        own old _CONTROL_ACCOUNT_CODES set, which still let the post
        through) into a hard, engine-level BLOCK — following a direct
        review with a professional accountant against a real
        reference implementation, which enforces this at the engine,
        never the view. Deliberately scoped to source == MANUAL only:
        DOMAIN_EVENT, OPENING_BALANCE, ASSET_ACQUISITION,
        PERIOD_CLOSING, and DEPRECIATION all touch control accounts
        (1201/1301/2001, as of this same review) legitimately, every
        single day — this guard must never block any of them. Checked
        here, in the one real write path every source goes through,
        not duplicated in each individual view.
        9 Sep 2026 — Phase 18, Task 18.3. `reverses`, if given, is
        set on the newly-created entry at TRUE creation time, through
        this same one real entry point — never a second write
        correcting it after the entry already exists. See
        JournalEntry.reverse() below for the real, one real method
        that actually uses this.        
        """
        if len(lines) < 2:
            raise ValueError(
                "A journal entry needs at least two lines to be a real "
                "double-entry posting."
            )

        zero = Decimal("0")
        total_debit  = sum((line.get("debit") or zero) for line in lines)
        total_credit = sum((line.get("credit") or zero) for line in lines)

        if total_debit != total_credit:
            raise ValueError(
                f"Journal entry is not balanced: total debit {total_debit} "
                f"!= total credit {total_credit}."
            )
        if total_debit == zero:
            raise ValueError("Journal entry has zero total value — nothing to post.")

        for line in lines:
            debit  = line.get("debit") or zero
            credit = line.get("credit") or zero
            if (debit > zero) == (credit > zero):
                raise ValueError(
                    f"Line for account {line['account']} must have exactly "
                    f"one of debit/credit set, not both or neither."
                )

        if source == cls.Source.MANUAL:
            control_codes_touched = sorted({
                line["account"].code for line in lines
                if getattr(line["account"], "is_control_account", False)
            })
            if control_codes_touched:
                raise ValueError(
                    f"Akun kontrol ({', '.join(control_codes_touched)}) tidak bisa "
                    f"menerima entri jurnal manual — saldo akun kontrol harus selalu "
                    f"sama dengan total sub-ledger terkait (mis. Piutang Usaha harus "
                    f"sama dengan total tagihan pelanggan yang belum lunas)."
                )

        with transaction.atomic():
            if accounting_period is None:
                # Shared lock: close() can't run while this entry is written.
                accounting_period = AccountingPeriod._covering(organization, posting_date)

            if accounting_period is None:
                raise ValueError(
                    f"Tidak ada periode akuntansi yang mencakup tanggal "
                    f"{posting_date} untuk organisasi '{organization.name}' — "
                    f"buat AccountingPeriod yang mencakup tanggal ini sebelum "
                    f"memposting jurnal."
                )
            if accounting_period.is_closed:
                raise ValueError(
                    f"Periode akuntansi {accounting_period.start_date}–"
                    f"{accounting_period.end_date} sudah ditutup — tidak bisa "
                    f"memposting jurnal apa pun ke periode ini."
                )
            if accounting_period.is_locked and source not in (
                cls.Source.MANUAL, cls.Source.PERIOD_CLOSING, cls.Source.DEPRECIATION,
            ):
                raise ValueError(
                    f"Periode akuntansi {accounting_period.start_date}–"
                    f"{accounting_period.end_date} sedang terkunci — hanya "
                    f"jurnal manual (adjusting journal) yang bisa diposting "
                    f"ke periode ini."
                )

            entry = cls.objects.create(
                organization=organization,
                posting_date=posting_date,
                accounting_period=accounting_period,
                source=source,
                event_type=event_type,
                reference_event_id=reference_event_id,
                memo=memo,
                reverses=reverses,
                created_by=created_by,
                status=cls.Status.POSTED,
            )
            JournalLine.objects.bulk_create([
                JournalLine(
                    organization=organization,
                    journal_entry=entry,
                    account=line["account"],
                    debit_amount=line.get("debit") or zero,
                    credit_amount=line.get("credit") or zero,
                    description=line.get("description", ""),
                )
                for line in lines
            ])
        return entry

    def reverse(
        self, *, posting_date, memo, created_by=None, source=None,
        event_type="", reference_event_id=None,
    ):
        """
        9 Sep 2026 — Phase 18, Task 18.3. The one real entry point for
        reversing an already-posted entry — generalized out of what
        used to be cancellations.py's own bespoke, invoice-specific
        flip logic (reverse_for_event(), Half A). Flips every real
        line THIS entry actually has — correct by construction, for
        any number of lines or accounts, never hardcoding which
        accounts are involved.

        `source`, if given, overrides the reversing entry's own
        source instead of inheriting self.source — used by
        JournalEntry.correct() (Task 18.7) to create the reversal
        directly as Source.CORRECTION from the start, never a
        create-then-mutate two-step.

        `event_type`/`reference_event_id`, if given, are threaded
        straight through to the real JournalEntry.post() call below
        — needed by cancellations.reverse_for_event(), which relies
        on reference_event_id for its own idempotency check (has this
        exact cancellation already been reversed?) and for
        trace_forward's own audit-trail resolution. A manual
        correction (Task 18.7) has no real backing event and leaves
        both at their real, honest defaults.

        `reverses` is always self — set at TRUE creation time via
        JournalEntry.post()'s own new parameter, never a second write
        after the fact.
        """
        lines = [
            {"account": line.account,
             "debit": line.credit_amount if line.credit_amount > 0 else None,
             "credit": line.debit_amount if line.debit_amount > 0 else None}
            for line in self.lines.all()
        ]
        return JournalEntry.post(
            organization=self.organization, posting_date=posting_date,
            source=source or self.source, memo=memo, created_by=created_by,
            event_type=event_type, reference_event_id=reference_event_id,
            lines=lines, reverses=self,
        )

    @classmethod
    def correct(cls, *, original, corrected_lines, posting_date, reason, created_by):
        """
        9 Sep 2026 — Phase 18, Task 18.7. The one real entry point for
        a closed-period correction — Chris's own confirmed call: no
        approval-workflow layer in this phase, mechanical enforcement
        of every real guardrail via one real method, not caller
        discipline. Real flow: original posted entry (untouched,
        immutable) -> reversal entry (Source.CORRECTION, linked via
        reverses) -> corrected entry (Source.CORRECTION). Both new
        entries post atomically — a correction that only half-
        completes must never exist.

        Mechanically enforces:
          1. original stays immutable -- never written to, only read
          2. no edit/delete of posted entries -- both new entries are
             real, fresh JournalEntry.post() calls
          3. reversal is linked via `reverses`, set at TRUE creation
             time (JournalEntry.reverse(), Task 18.3) -- never a
             second write correcting it after the fact
          4. posting_date resolves through JournalEntry.post()'s own
             existing period lookup -- can never land back in the
             closed period the original belongs to
          5. both new entries are tagged Source.CORRECTION from
             creation, never inheriting the original's own source
          6. `reason` is required, non-blank
          7. `created_by` is a required parameter -- no default, and
             explicitly checked below rather than left to a bare
             TypeError if a caller ever passes None
        The calling endpoint stays owner-only, same gate as
        ManualJournalListCreateView -- guardrail #8, enforced at the
        view layer, not duplicated here.

        9 Sep 2026 — real, additional guard found while implementing
        this against the real `reverses`/`reversed_by` link (Task
        18.3): nothing else in this codebase stops reversing an entry
        that has ALREADY been reversed once. A second reversal of the
        same lines would double-reverse the original — the ledger
        would end up NET WRONG, not neutral, for every account those
        lines touch. Blocked outright here, not left as an
        unenforced assumption.
        """
        if not reason or not reason.strip():
            raise ValueError("Alasan koreksi wajib diisi.")
        if created_by is None:
            raise ValueError("Koreksi periode tertutup harus memiliki pencatat (created_by) yang jelas.")

        with transaction.atomic():
            original.lock_row("status")  # two devices can't both reverse it
            if original.reversed_by.exists():
                raise ValueError(
                    f"Entri {original.entry_number} sudah pernah dibalik sebelumnya — "
                    f"tidak bisa dibalik dua kali."
                )
            reversal = original.reverse(
                posting_date=posting_date,
                memo=f"Koreksi — pembalikan {original.entry_number}: {reason}",
                created_by=created_by, source=cls.Source.CORRECTION,
            )
            correction = cls.post(
                organization=original.organization, posting_date=posting_date,
                source=cls.Source.CORRECTION, memo=f"Koreksi — {reason}",
                created_by=created_by, lines=corrected_lines,
            )
        return reversal, correction    

class JournalLine(TenantScopedModel):
    """
    One debit or credit line within a JournalEntry. account is
    PROTECT, not CASCADE/SET_NULL — same Principle 2 reasoning as
    Part/PartUsage elsewhere: an Account with real posted history can
    never be deleted out from under that history.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.CASCADE, related_name="lines",
        verbose_name="Entri Jurnal",
    )
    account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="journal_lines",
        verbose_name="Akun",
    )
    debit_amount  = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"), verbose_name="Debit")
    credit_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0"), verbose_name="Kredit")
    description = models.CharField(max_length=255, blank=True, verbose_name="Keterangan")
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Journal Line"
        verbose_name_plural  = "Journal Lines"
        ordering             = ["created_at"]
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(debit_amount__gt=0, credit_amount=0)
                    | models.Q(credit_amount__gt=0, debit_amount=0)
                ),
                name="journalline_exactly_one_side",
            ),
        ]

    def __str__(self):
        side = f"Dr {self.debit_amount}" if self.debit_amount else f"Cr {self.credit_amount}"
        return f"{self.account.code} {side}"

    def _resolve_organization(self):
        return self.journal_entry.organization

"""
Real, manual bank-statement reconciliation — v1 scope, per the Phase
17 design spec: manual statement entry only, no live bank-feed
integration (Open Decision #20). Synchronous, no event bus — matching
BankStatementLine/ReconciliationMatch are both a read-and-match
concern entirely internal to this app, never a domain event another
app needs to react to (same "would this still make sense if the
event bus were deleted?" test Asset.record()/AccountingPeriod.close()
already pass).

Neither model ever touches JournalEntry/JournalLine's own write path
— a BankStatementLine is never part of the real ledger, and a
ReconciliationMatch creates or alters NOTHING in it either. Directly
aligned with Principle #15 (Immutable-on-Post): reconciling a
statement line can never cause drift, because it never mutates a
posted fact, only annotates a correspondence between two already-
real, already-correct records.
"""


class BankStatementLine(TenantScopedModel):
    """
    One real, manually-entered line from a bank statement. Never
    itself part of the real ledger — purely a second, independent
    record of what the bank itself reports, to be compared against
    what this system already posted.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="statement_lines",
        verbose_name="Akun",
    )
    statement_date = models.DateField(verbose_name="Tanggal Transaksi")
    description = models.CharField(max_length=255, verbose_name="Keterangan")
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, verbose_name="Jumlah",
        help_text="Positif untuk uang masuk, negatif untuk uang keluar.",
    )
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Dicatat Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Bank Statement Line"
        verbose_name_plural  = "Bank Statement Lines"
        ordering             = ["-statement_date"]

    def __str__(self):
        return f"{self.account.code} {self.statement_date} {self.amount}"

    @property
    def is_matched(self) -> bool:
        """
        Computed, never stored — same "never a second source of
        truth" discipline as Asset.accumulated_depreciation/
        book_value (both derived live from real
        AssetDepreciationEntry rows, never a cached field that could
        drift). A statement line is matched exactly when a real
        ReconciliationMatch row references it — nothing else needs
        to track or sync this.
        """
        return self.matches.exists()

    @classmethod
    def record(cls, *, organization, account_code, statement_date, description, amount, created_by=None):
        """The one real entry point for manually entering a
        statement line. `account_code` resolved the same way every
        other real posting in this codebase resolves one
        (Account.resolve()) — never a bare Account UUID."""
        account = Account.resolve(organization, account_code)
        if amount == Decimal("0"):
            raise ValueError("Jumlah baris rekening koran tidak boleh nol.")
        return cls.objects.create(
            organization=organization, account=account, statement_date=statement_date,
            description=description, amount=amount, created_by=created_by,
        )


class ReconciliationMatch(TenantScopedModel):
    """
    One real correspondence between a BankStatementLine and a
    JournalLine. `statement_line`/`journal_line` are both PROTECT —
    same "a target with real linked history must never vanish out
    from under it" discipline as JournalLine.account: deleting a
    matched statement line or journal line is blocked until the
    match itself is removed first.

    Real grain: one row per (statement_line, journal_line) PAIR — a
    genuine 1-to-many correspondence (one statement line matching
    several journal lines, or vice versa) is supported by
    CONSTRUCTION, simply as multiple rows sharing one side. Full
    N-to-N combination matching is deliberately deferred (Open
    Decision #22).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    statement_line = models.ForeignKey(
        BankStatementLine, on_delete=models.PROTECT, related_name="matches",
        verbose_name="Baris Rekening Koran",
    )
    journal_line = models.ForeignKey(
        JournalLine, on_delete=models.PROTECT, related_name="reconciliation_matches",
        verbose_name="Baris Jurnal",
    )
    matched_at = models.DateTimeField(auto_now_add=True)
    matched_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="Dicocokkan Oleh",
    )

    class Meta:
        verbose_name        = "Reconciliation Match"
        verbose_name_plural  = "Reconciliation Matches"
        ordering             = ["-matched_at"]
        unique_together      = [("statement_line", "journal_line")]

    def __str__(self):
        return f"{self.statement_line} <-> {self.journal_line}"

    def _resolve_organization(self):
        return self.statement_line.organization

    @classmethod
    def record(cls, *, statement_line, journal_line, matched_by=None):
        """
        The one real entry point. Validates BEFORE writing: same
        organization on both sides (tenant isolation — a match must
        never span two different shops), and journal_line's own
        account must be the SAME account as statement_line — the
        entire point of reconciliation is comparing one real account
        against its own bank statement; matching a Cash statement
        line against a COGS journal line would be structurally
        meaningless. The unique_together above is the final DB-level
        backstop against a genuine duplicate pairing.
        """
        if statement_line.organization_id != journal_line.journal_entry.organization_id:
            raise ValueError("Baris rekening koran dan baris jurnal harus berasal dari organisasi yang sama.")
        if journal_line.account_id != statement_line.account_id:
            raise ValueError(
                f"Baris jurnal ini terkait akun {journal_line.account.code}, bukan "
                f"{statement_line.account.code} — hanya baris jurnal pada akun yang sama "
                f"dengan baris rekening koran yang bisa dicocokkan."
            )
        if cls.objects.filter(statement_line=statement_line, journal_line=journal_line).exists():
            raise ValueError("Baris ini sudah pernah dicocokkan satu sama lain.")

        return cls.objects.create(
            organization=statement_line.organization,
            statement_line=statement_line, journal_line=journal_line, matched_by=matched_by,
        )

class AssetCategory(TenantScopedModel):
    """
    4 Oct 2026 — Fixed-asset categories, Chris's explicit sign-off: robust,
    predictable, future-proof. Real gap this closes, confirmed directly
    against CV Arya Motor's own real assets (a lift, tools, two vehicles):
    every asset acquisition and every month's depreciation run posted to
    the SAME single hardcoded pair of accounts (1401/1402, plus 6004 for
    the expense side) regardless of what the asset actually was — a shop's
    building and its hand tools, if it had both, could never be told apart
    in the books.

    Deliberately NOT a free-form admin "account mapping" screen (Chris's
    own explicit call, 4 Oct 2026, after reviewing Aris's reference system's
    much larger mapping surface) — this is scoped to exactly one real,
    confirmed dimension: fixed-asset categories. Two seeded rows
    (Peralatan, Kendaraan), no add-category UI this batch. If a real need
    for more surfaces later, this model already carries the right shape to
    extend from — see this file's own design-doc discussion for why that
    extension would be additive, not a rewrite.

    Account codes, not FKs to Account — same established pattern Asset.
    record() and OpeningBalanceOtherLine already use everywhere else in
    this file: resolved via Account.resolve() at the moment of posting,
    not a direct foreign key. This avoids a seeding-order dependency (an
    AssetCategory row can exist before its own Account rows do, exactly
    like every other code-based reference in this codebase) and gives the
    same clear, actionable error (Account.resolve()'s own "has the Chart
    of Accounts been seeded?" message) if something is ever genuinely
    missing.

    `default_useful_life_months` is a CONVENIENCE PREFILL only — Chris's
    explicit sign-off: "category values are convenience defaults, not
    rigid locks." The frontend form pre-fills from this when a category is
    picked, but the person entering an asset can always override it. Never
    enforced or validated against here.

    `is_default` — a stable, non-human-editable marker for "the category a
    legacy or not-yet-categorized asset belongs to," used by
    Asset.record()'s own backward-compatible fallback (see that method's
    own docstring). Deliberately a boolean, not a lookup by `name` — this
    codebase's own established discipline is that a human-editable display
    label is never a safe identifier to resolve by (same reasoning behind
    every other code-based, not name-based, reference in this file). No
    hard DB constraint enforcing "at most one default per org" yet — there
    is no UI to create a second category at all this batch, so the real
    risk is effectively zero; worth a real constraint if an add-category
    screen is ever built.
    """
    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, verbose_name="Nama Kategori")
    fixed_asset_account_code = models.CharField(
        max_length=10, verbose_name="Kode Akun Aset Tetap",
        help_text="Akun yang didebit saat aset dalam kategori ini diperoleh.",
    )
    accumulated_depreciation_account_code = models.CharField(
        max_length=10, verbose_name="Kode Akun Akumulasi Penyusutan",
        help_text="Akun kontra-aset yang dikredit setiap bulan saat aset dalam kategori ini disusutkan.",
    )
    depreciation_expense_account_code = models.CharField(
        max_length=10, verbose_name="Kode Akun Beban Penyusutan",
        help_text="Akun beban yang didebit setiap bulan saat aset dalam kategori ini disusutkan.",
    )
    default_useful_life_months = models.PositiveIntegerField(
        null=True, blank=True, verbose_name="Umur Manfaat Default (Bulan)",
        help_text="Hanya nilai awal (prefill) pada form — selalu bisa diubah manual per aset.",
    )
    is_default = models.BooleanField(
        default=False, verbose_name="Kategori Default",
        help_text="Kategori yang dipakai untuk aset lama/legacy yang belum dikategorikan — "
                  "satu per organisasi, ditentukan oleh seeding, bukan oleh pengguna.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Asset Category"
        verbose_name_plural  = "Asset Categories"
        ordering             = ["name"]
        unique_together      = [("organization", "name")]

    def __str__(self):
        return f"{self.name} ({self.organization})"

    @classmethod
    def get_default(cls, organization):
        """
        The one real entry point for "the category a legacy or not-yet-
        categorized asset belongs to" — used by Asset.record()'s own
        backward-compatible fallback when no category is explicitly given.
        Raises a clear, actionable error if seeding genuinely never ran for
        this org — same "has the Chart of Accounts been seeded?" style
        precedent as Account.resolve().
        """
        category = cls.objects.filter(organization=organization, is_default=True).first()
        if category is None:
            raise ValueError(
                f"Tidak ada kategori aset default untuk organisasi '{organization.name}' — "
                f"sudah dijalankan seeding kategori aset (python manage.py seed_coa)?"
            )
        return category


class AccountRole(models.TextChoices):
    """
    6 Oct 2026 — Account Role Mapping, Batch 1 (global dependency
    layer). Sansan's own explicit scope correction, confirmed against
    the real posting_engine.py/models.py via an AST sweep of every
    4-digit string literal: these are the 14 account codes Arthasee's
    own posting rules hardcode today — 12 in posting_engine.py's
    resolve(), plus 2 more here in models.py (OpeningBalanceSession.
    post()'s equity plug, AccountingPeriod.close()'s net-income
    closing entry).

    This is Arthasee's own internal dependency list, NOT the complete
    Account Mapping architecture and NOT a shop-facing catalog —
    contextual roles (item/service category, tax, payment method) are
    a separate, later design layer. AssetCategory already owns fixed-
    asset roles on its own per-category axis (1401/1402/6004,
    1403/1404/6007, ...) and is deliberately NOT folded in here — a
    different axis (one-to-many) from this one (one-to-one, org-wide).

    Role names corrected against the real seeded COA (coa.py), not
    against what an event's own name implies: MATERIAL_COGS (5001) is
    seeded as "HPP Sparepart (COGS)", and WorkOrderCompleted's own
    docstring confirms the amount posted there is parts cost released
    from WIP, never labor — an earlier "COGS_SERVICE" draft name was
    wrong, not just a style nit. STOCK_OPNAME_SURPLUS/_SHORTAGE
    (4004/5004) are seeded specifically for stock-opname variance
    (PENDAPATAN_LAIN_LAIN subtype), not a generic revenue/COGS
    catch-all.

    Naming WIP (1302) a role mirrors an already-live, unconditional
    posting target (PartConsumed debits it, WorkOrderCompleted
    credits it, today, in production) — it does not finalize or
    reopen Arthasee's WIP-vs-direct-COGS accounting policy. That
    policy question, if it needs revisiting, is separate and prior.
    """
    CASH                   = "CASH", "Kas"
    BANK                   = "BANK", "Bank"
    AR                     = "AR", "Piutang Usaha"
    AP                     = "AP", "Utang Usaha"
    GR_IR                  = "GR_IR", "Persediaan Belum Ditagih"
    INVENTORY              = "INVENTORY", "Persediaan"
    WIP                    = "WIP", "Barang Dalam Proses"
    REVENUE_SERVICE        = "REVENUE_SERVICE", "Pendapatan Jasa"
    REVENUE_PARTS          = "REVENUE_PARTS", "Pendapatan Suku Cadang"
    STOCK_OPNAME_SURPLUS   = "STOCK_OPNAME_SURPLUS", "Selisih Stok Opname (Kelebihan)"
    MATERIAL_COGS          = "MATERIAL_COGS", "HPP Sparepart (COGS)"
    STOCK_OPNAME_SHORTAGE  = "STOCK_OPNAME_SHORTAGE", "Selisih Stok Opname (Kekurangan)"
    OPENING_BALANCE_EQUITY = "OPENING_BALANCE_EQUITY", "Ekuitas Saldo Awal"
    RETAINED_EARNINGS      = "RETAINED_EARNINGS", "Laba Ditahan"


class AccountRoleMapping(TenantScopedModel):
    """
    6 Oct 2026 — Account Role Mapping, Batch 1. One row per (organization,
    role) — which real account code this org posts a given global role
    to. Seeded for every org with today's exact hardcoded code
    (coa.seed_account_role_mappings()) the same moment the rest of the
    COA is seeded, so a shop that never touches this table posts the
    byte-identical journal entry it always has.

    account_code is a plain CharField, NOT a ForeignKey to Account —
    same established pattern AssetCategory's own fixed_asset_account_code
    etc. already use. Account.code is immutable for the life of the row
    (apply_edit() above never accepts code as a kwarg), so a string
    carries the identical safety guarantee an FK would, resolved via
    Account.resolve() at the moment of posting — this also avoids a
    seeding-order dependency, exactly like every other code-based
    reference in this file.

    Deliberately NOT a shop-facing "Account Mapping" page yet — this
    batch is the backend foundation only, proven invisible-by-default
    first. The actual mapping UI is a separate, later batch, same
    "build the mechanism, prove it's silent, then expose it" split
    already used for AssetCategory.
    """
    id   = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    role = models.CharField(max_length=30, choices=AccountRole.choices, verbose_name="Peran Akun")
    account_code = models.CharField(max_length=10, verbose_name="Kode Akun")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Account Role Mapping"
        verbose_name_plural  = "Account Role Mappings"
        ordering             = ["role"]
        unique_together      = [("organization", "role")]

    def __str__(self):
        return f"{self.role} → {self.account_code} ({self.organization})"

    @classmethod
    def resolve(cls, organization, role):
        """
        The one real entry point for turning a global AccountRole into
        this organization's own real account code — journal_generator.
        post_for_event() is the one real caller. Same error style as
        Account.resolve() itself: loud and actionable, never a silent
        None, since a missing mapping means seeding never ran for this
        org (or ran before this feature existed).
        """
        try:
            return cls.objects.get(organization=organization, role=role).account_code
        except cls.DoesNotExist as exc:
            raise ValueError(
                f"No AccountRoleMapping for role={role!r} found for organization "
                f"{organization.name!r} — has the Chart of Accounts been "
                f"seeded (python manage.py seed_coa)?"
            ) from exc


class AssetSequence(TenantScopedModel):
    """Mirrors every other Sequence model in this codebase exactly."""
    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    last_sequence = models.PositiveIntegerField(default=0, verbose_name="Nomor Urut Terakhir")

    class Meta:
        verbose_name        = "Asset Sequence"
        verbose_name_plural  = "Asset Sequences"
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


class Asset(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number          = models.CharField(max_length=30, editable=False, verbose_name="Nomor Aset")
    sequence_number = models.PositiveIntegerField(editable=False, verbose_name="Nomor Urut")
    name = models.CharField(max_length=200, verbose_name="Nama Aset")
    acquisition_date = models.DateField(verbose_name="Tanggal Perolehan")
    cost = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Harga Perolehan")
    useful_life_months = models.PositiveIntegerField(verbose_name="Umur Manfaat (Bulan)")
    method = models.CharField(
        max_length=20, choices=[("straight_line", "Garis Lurus")],
        default="straight_line", verbose_name="Metode Penyusutan",
    )
    # 4 Oct 2026 — PROTECT: same "a target with real linked history must
    # never vanish out from under it" discipline as every other real FK in
    # this file (Account.parent, JournalLine.account). There is no delete
    # path for AssetCategory at all this batch, but PROTECT is still the
    # right, consistent default regardless of whether that path exists yet.
    category = models.ForeignKey(
        "AssetCategory", on_delete=models.PROTECT, related_name="assets",
        verbose_name="Kategori Aset",
    )
    is_active = models.BooleanField(default=True, verbose_name="Aktif")
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Asset"
        verbose_name_plural  = "Assets"
        ordering             = ["-acquisition_date"]
        unique_together      = [("organization", "number")]

    def __str__(self):
        return f"{self.number} — {self.name}"

    @property
    def monthly_depreciation(self):
        return (self.cost / self.useful_life_months).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def accumulated_depreciation(self):
        return sum((e.amount for e in self.depreciation_entries.all()), Decimal("0"))

    @property
    def book_value(self):
        return self.cost - self.accumulated_depreciation

    def save(self, *args, **kwargs):
        creating = self._state.adding
        if creating and not self.number:
            self.sequence_number = AssetSequence.next_number(self.organization)
            self.number = f"AST/{self.sequence_number:05d}"
        super().save(*args, **kwargs)

    @classmethod
    def record(
        cls, *, organization, name, acquisition_date, cost, useful_life_months,
        category=None, method="cash", created_by=None, post_acquisition_entry=True,
    ):
        """
        4 Oct 2026 — `category` is OPTIONAL, defaulting to AssetCategory.
        get_default(organization) when omitted. This is deliberate, not an
        oversight: OpeningBalanceSession.post() calls this method for a
        legacy asset entered at onboarding WITHOUT ever passing category —
        that call site is intentionally left completely untouched this
        batch (Chris's own explicit call to keep onboarding out of scope).
        Falling back to the default category, which carries the exact same
        account codes (1401/1402/6004) that call site always posted to
        anyway, means this is a behavior-preserving change for onboarding,
        not a silent regression.
        """
        if cost is None or cost <= Decimal("0"):
            raise ValueError("Harga perolehan aset harus lebih dari nol.")
        if useful_life_months is None or useful_life_months <= 0:
            raise ValueError("Umur manfaat aset harus lebih dari nol bulan.")
        if category is None:
            category = AssetCategory.get_default(organization)

        with transaction.atomic():
            AccountingPeriod.assert_open_for_posting(organization, acquisition_date)

            asset = cls.objects.create(
                organization=organization, name=name, acquisition_date=acquisition_date,
                cost=cost, useful_life_months=useful_life_months, category=category,
                created_by=created_by,
            )

            if post_acquisition_entry:
                if method not in ("cash", "bank"):
                    raise ValueError("Metode pembayaran harus 'cash' atau 'bank'.")
                cash_or_bank_code = "1001" if method == "cash" else "1101"
                JournalEntry.post(
                    organization=organization,
                    posting_date=acquisition_date,
                    source=JournalEntry.Source.ASSET_ACQUISITION,
                    memo=f"Perolehan aset — {asset.number} {name}",
                    created_by=created_by,
                    lines=[
                        {"account": Account.resolve(organization, category.fixed_asset_account_code), "debit": cost},
                        {"account": Account.resolve(organization, cash_or_bank_code), "credit": cost},
                    ],
                )

        return asset


class DepreciationRun(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    accounting_period = models.ForeignKey(
        AccountingPeriod, on_delete=models.PROTECT, related_name="depreciation_runs",
        verbose_name="Periode Akuntansi",
    )
    journal_entry = models.OneToOneField(
        JournalEntry, on_delete=models.PROTECT, null=True, blank=True,
        related_name="depreciation_run", verbose_name="Jurnal Penyusutan",
    )
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"), verbose_name="Total Penyusutan")
    run_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Depreciation Run"
        verbose_name_plural  = "Depreciation Runs"
        unique_together      = [("organization", "accounting_period")]

    def __str__(self):
        return f"{self.accounting_period} — {self.total_amount}"

    @classmethod
    def execute(cls, *, organization, accounting_period, run_by=None):
        """
        4 Oct 2026 — now groups eligible entries by asset.category and
        posts one debit/credit pair PER CATEGORY touched this run, instead
        of always posting a single pair to the hardcoded 6004/1402. The
        real per-asset eligibility and amount logic directly below
        (same-month-as-acquisition skip, already-fully-depreciated skip,
        remaining/is_final_month/amount) is UNCHANGED — only the posting
        step, at the bottom of this method, is different. For an org where
        every asset is still in the one default category — true for every
        shop today, until a Kendaraan asset is deliberately recategorized —
        this produces the exact same two lines, same accounts, same total,
        as the code it replaces.

        select_related("category") added to the existing select_for_update()
        chain — grouping by category and resolving its account codes per
        asset would otherwise be a real N+1 query pattern.
        """
        with transaction.atomic():
            assets = (
                Asset.objects
                .filter(organization=organization, is_active=True)
                .select_related("category")
                .select_for_update()
            )

            entries_to_create = []

            for asset in assets:
                same_month_as_acquisition = (
                    accounting_period.start_date.year == asset.acquisition_date.year
                    and accounting_period.start_date.month == asset.acquisition_date.month
                )
                if same_month_as_acquisition or accounting_period.start_date < asset.acquisition_date:
                    continue

                entries_so_far = asset.depreciation_entries.count()
                if entries_so_far >= asset.useful_life_months:
                    continue

                remaining = asset.cost - asset.accumulated_depreciation
                is_final_month = (entries_so_far + 1) >= asset.useful_life_months
                amount = remaining if is_final_month else asset.monthly_depreciation

                if amount <= Decimal("0"):
                    continue

                entries_to_create.append((asset, amount, is_final_month))

            if not entries_to_create:
                return cls.objects.create(
                    organization=organization, accounting_period=accounting_period,
                    journal_entry=None, total_amount=Decimal("0"),
                )

            zero = Decimal("0")
            total = sum((amount for _, amount, _ in entries_to_create), zero)

            # One (expense, accumulated-depreciation) pair per category
            # actually touched this run — every pair is individually
            # balanced by construction, so the overall entry balances too;
            # JournalEntry.post() itself only validates the OVERALL total,
            # never requires any particular line pairing (confirmed by
            # reading that method in full).
            by_category: dict = {}
            for asset, amount, _ in entries_to_create:
                by_category[asset.category_id] = by_category.get(asset.category_id, zero) + amount

            lines = []
            for category_id, category_total in by_category.items():
                category = next(a.category for a, _, _ in entries_to_create if a.category_id == category_id)
                lines.append({
                    "account": Account.resolve(organization, category.depreciation_expense_account_code),
                    "debit": category_total,
                    "description": f"Penyusutan — {category.name}",
                })
                lines.append({
                    "account": Account.resolve(organization, category.accumulated_depreciation_account_code),
                    "credit": category_total,
                    "description": f"Penyusutan — {category.name}",
                })

            journal_entry = JournalEntry.post(
                organization=organization,
                posting_date=accounting_period.end_date,
                source=JournalEntry.Source.DEPRECIATION,
                memo=f"Penyusutan aset — {accounting_period.start_date}–{accounting_period.end_date}",
                created_by=run_by,
                lines=lines,
            )

            run = cls.objects.create(
                organization=organization, accounting_period=accounting_period,
                journal_entry=journal_entry, total_amount=total,
            )

            AssetDepreciationEntry.objects.bulk_create([
                AssetDepreciationEntry(
                    organization=organization, asset=asset, depreciation_run=run, amount=amount,
                )
                for asset, amount, _ in entries_to_create
            ])

            fully_depreciated_ids = [asset.id for asset, _, is_final in entries_to_create if is_final]
            if fully_depreciated_ids:
                Asset.objects.filter(pk__in=fully_depreciated_ids).update(is_active=False)

            return run


class AssetDepreciationEntry(TenantScopedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        Asset, on_delete=models.PROTECT, related_name="depreciation_entries",
        verbose_name="Aset",
    )
    depreciation_run = models.ForeignKey(
        DepreciationRun, on_delete=models.PROTECT, related_name="entries",
        verbose_name="Penyusutan Bulan Ini",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Jumlah Penyusutan")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Asset Depreciation Entry"
        verbose_name_plural  = "Asset Depreciation Entries"
        ordering             = ["created_at"]
        unique_together      = [("asset", "depreciation_run")]

    def __str__(self):
        return f"{self.asset.name} — {self.amount} ({self.depreciation_run})"

    def _resolve_organization(self):
        return self.asset.organization


# =============================================================================
# Opening Balance — new-workshop onboarding (3 Sep 2026)
# =============================================================================

class OpeningBalanceSession(TenantScopedModel):
    class Status(models.TextChoices):
        DRAFT  = "DRAFT", "Draf"
        POSTED = "POSTED", "Terposting"

    id         = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    start_date = models.DateField(verbose_name="Tanggal Mulai Akuntansi")
    status     = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, verbose_name="Status")
    journal_entry = models.OneToOneField(
        JournalEntry, on_delete=models.PROTECT, null=True, blank=True,
        related_name="opening_balance_session", verbose_name="Jurnal Saldo Awal",
    )
    posted_at = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Diposting")
    posted_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="Diposting Oleh",
    )
    # 17 Sep 2026 — Brand-New Workshop Readiness, Pillar 2 (Opening
    # Position). Real, deliberate gap this closes: an empty DRAFT
    # session (nothing entered yet) was previously indistinguishable
    # from a genuinely new business with a real, honest zero opening
    # position — the readiness check couldn't tell "hasn't finished
    # data entry" from "has nothing to enter" without this explicit,
    # separate confirmation. See confirm_zero() below for the one
    # real entry point — never set by simply leaving the session
    # empty.
    confirmed_zero_at = models.DateTimeField(null=True, blank=True, verbose_name="Waktu Dikonfirmasi Nihil")
    confirmed_zero_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="Dikonfirmasi Nihil Oleh",
    )
    created_by = models.ForeignKey(
        "authentication.CustomUser", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", verbose_name="Dibuat Oleh",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Opening Balance Session"
        verbose_name_plural  = "Opening Balance Sessions"
        unique_together      = [("organization",)]

    def __str__(self):
        return f"{self.organization} — saldo awal {self.start_date} ({self.status})"

    def _validate_before_posting(self):
        for cash in self.cash_lines.all():
            if cash.amount <= Decimal("0"):
                raise ValueError(f"Saldo awal kas/bank untuk akun {cash.account_code} harus lebih dari nol.")
        for part in self.part_lines.all():
            if part.quantity <= Decimal("0"):
                raise ValueError(f"Jumlah stok awal untuk '{part.part_name}' harus lebih dari nol.")
            if part.cost_price < Decimal("0"):
                raise ValueError(f"Harga pokok awal untuk '{part.part_name}' tidak boleh negatif.")
        for asset in self.asset_lines.all():
            if asset.current_book_value <= Decimal("0"):
                raise ValueError(f"Nilai buku aset '{asset.name}' harus lebih dari nol.")
            if asset.remaining_useful_life_months <= 0:
                raise ValueError(f"Sisa umur manfaat aset '{asset.name}' harus lebih dari nol bulan.")
        for ar in self.receivable_lines.all():
            if ar.balance_due <= Decimal("0"):
                raise ValueError(f"Saldo piutang awal untuk '{ar.customer.name}' harus lebih dari nol.")
        for ap in self.payable_lines.all():
            if ap.balance_due <= Decimal("0"):
                raise ValueError(f"Saldo utang awal untuk '{ap.supplier.name}' harus lebih dari nol.")
        for other in self.other_lines.all():
            if other.amount <= Decimal("0"):
                raise ValueError(f"Jumlah untuk akun {other.account_code} harus lebih dari nol.")

    def _build_line_specs(self):
        """
        8 Sep 2026 — the one real, shared calculation behind BOTH
        post() and the new preview endpoint (Chris/Aris's own
        confirmed hybrid design for the Opening Balance Equity plug).
        Returns RAW specs — account_code, debit/credit amount,
        description — never a resolved Account instance and never a
        created Part/Asset row. This is what GUARANTEES the exact
        figure Made reviews on the pre-commit screen is the exact
        figure that gets committed a moment later: preview and
        post() both call this same method, so they cannot drift
        apart on the arithmetic even if one of them is later edited
        without the other.

        `part_line`/`asset_line` keys carry the originating model
        instance back to post() so IT knows which real Part/Asset to
        create and which row to update afterward — the preview path
        never looks at either key, since a preview must never create
        a real side-effecting row.
        """
        specs = []

        for cash in self.cash_lines.all():
            specs.append({
                "account_code": cash.account_code, "debit": cash.amount, "credit": None,
                "description": "Saldo awal kas/bank",
            })

        for part_line in self.part_lines.all():
            amount = part_line.quantity * part_line.cost_price
            if amount > Decimal("0"):
                specs.append({
                    "account_code": "1301", "debit": amount, "credit": None,
                    "description": f"Saldo awal stok — {part_line.part_name}",
                    "part_line": part_line,
                })

        for asset_line in self.asset_lines.all():
            specs.append({
                "account_code": "1401", "debit": asset_line.current_book_value, "credit": None,
                "description": f"Saldo awal aset — {asset_line.name}",
                "asset_line": asset_line,
            })

        for ar in self.receivable_lines.all():
            specs.append({
                "account_code": "1201", "debit": ar.balance_due, "credit": None,
                "description": f"Saldo awal piutang — {ar.customer.name}",
            })

        for ap in self.payable_lines.all():
            specs.append({
                "account_code": "2001", "debit": None, "credit": ap.balance_due,
                "description": f"Saldo awal utang — {ap.supplier.name}",
            })

        for other in self.other_lines.all():
            spec = {
                "account_code": other.account_code, "description": other.description,
                "debit": None, "credit": None,
            }
            if other.side == OpeningBalanceOtherLine.Side.DEBIT:
                spec["debit"] = other.amount
            else:
                spec["credit"] = other.amount
            specs.append(spec)

        return specs

    def compute_variance(self):
        """
        8 Sep 2026 — the real, explicit variance computation behind
        the new pre-commit review gate (GET .../opening-balance/
        preview/). Chris/Aris's own confirmed doctrine: NEVER balance
        silently — Made must see this exact figure before committing.
        `plug_side` names which side (debit/credit) the 3002 plug
        line will land on if he proceeds — None when already
        balanced, matching JournalEntry.post()'s own "nothing to
        plug" case.
        """
        zero = Decimal("0")
        specs = self._build_line_specs()
        total_debit  = sum((s["debit"] or zero) for s in specs)
        total_credit = sum((s["credit"] or zero) for s in specs)
        if total_debit == total_credit:
            return {
                "total_debit": total_debit, "total_credit": total_credit,
                "variance": zero, "is_balanced": True, "plug_side": None,
            }
        variance = abs(total_debit - total_credit)
        plug_side = "credit" if total_debit > total_credit else "debit"
        return {
            "total_debit": total_debit, "total_credit": total_credit,
            "variance": variance, "is_balanced": False, "plug_side": plug_side,
        }

    def post(self, *, posted_by=None, confirm_variance=False):
        """
        The one real entry point — posts every line item across all
        six categories into ONE consolidated JournalEntry, matching
        the canonical onboarding doctrine's own worked example
        exactly (one opening journal, not N separate ones).

        8 Sep 2026 — real, explicit Opening Balance Equity plug
        added, Chris and Aris's own confirmed hybrid design following
        direct review against a real reference implementation:
        JournalEntry.post() itself stays 100% strict — no hidden
        balancing anywhere inside the engine, the "no mystery plug"
        guarantee this whole system was built on is completely
        unchanged. This orchestration layer is the ONE, deliberate,
        visible place a variance is ever allocated. Posts any
        variance to 3002 (Ekuitas Saldo Awal) — kept deliberately
        separate from 3001 (Owner Capital), so a real, explicit
        capital contribution Made states himself is never silently
        mixed together with a rounding/data-entry variance the
        system allocated on his behalf.

        8 Sep 2026 — real, second fix, found by the test suite's own
        test_unbalanced_session_rejected_with_400 immediately after
        the plug above first shipped: the plug alone made ANY
        variance silently succeed, whether or not the frontend ever
        actually showed Made the number first — nothing stopped a
        client from calling this endpoint directly, skipping the new
        preview screen entirely. That directly contradicts Chris's
        own explicit confirmation: "Made must explicitly review and
        confirm the variance before the system calls the final
        commit." `confirm_variance` closes that gap — defaults to
        False (fail closed, matching this whole codebase's own
        established discipline for anything consequential), and this
        method now REFUSES to proceed when a real variance exists and
        confirm_variance wasn't explicitly passed True. A session
        that's already balanced needs no confirmation at all — there
        is nothing to confirm — so confirm_variance is only ever
        consulted once a real variance is already known to exist.
        """
        from apps.inventory.models import Part, StockAdjustment

        with transaction.atomic():
            locked_self = OpeningBalanceSession.objects.select_for_update().get(pk=self.pk)
            if locked_self.status != self.Status.DRAFT:
                raise ValueError("Sesi saldo awal ini sudah pernah diposting.")

            self._validate_before_posting()

            from apps.accounting.periods import ensure_period_for_org, safe_local_date
            from django.utils import timezone
            today = safe_local_date(timezone.now())
            cursor_year, cursor_month = self.start_date.year, self.start_date.month
            while (cursor_year, cursor_month) <= (today.year, today.month):
                ensure_period_for_org(self.organization, cursor_year, cursor_month)
                if cursor_month == 12:
                    cursor_year, cursor_month = cursor_year + 1, 1
                else:
                    cursor_month += 1

            AccountingPeriod.assert_open_for_posting(self.organization, self.start_date)

            specs = self._build_line_specs()
            lines = []

            for spec in specs:
                if "part_line" in spec:
                    part_line = spec["part_line"]
                    part = Part.objects.create(
                        organization=self.organization, name=part_line.part_name,
                        sku=part_line.sku, unit=part_line.unit,
                        current_stock=Decimal("0"), cost_price=part_line.cost_price,
                    )
                    StockAdjustment.objects.create(
                        organization=self.organization, part=part,
                        quantity_change=part_line.quantity, reason="opening_balance",
                        notes=f"Saldo awal — sesi {self.id}",
                    )
                    part_line.part = part
                    part_line.save(update_fields=["part"])
                elif "asset_line" in spec:
                    asset_line = spec["asset_line"]
                    asset = Asset.record(
                        organization=self.organization, name=asset_line.name,
                        acquisition_date=self.start_date, cost=asset_line.current_book_value,
                        useful_life_months=asset_line.remaining_useful_life_months,
                        created_by=posted_by, post_acquisition_entry=False,
                    )
                    asset_line.asset = asset
                    asset_line.save(update_fields=["asset"])

                lines.append({
                    "account": Account.resolve(self.organization, spec["account_code"]),
                    "debit": spec["debit"],
                    "credit": spec["credit"],
                    "description": spec["description"],
                })

            zero = Decimal("0")
            total_debit  = sum((line["debit"] or zero) for line in lines)
            total_credit = sum((line["credit"] or zero) for line in lines)
            if total_debit != total_credit:
                variance = abs(total_debit - total_credit)
                if not confirm_variance:
                    raise ValueError(
                        f"Saldo awal belum seimbang — selisih Rp{variance} akan "
                        f"dibukukan ke akun 3002 (Ekuitas Saldo Awal). Tinjau "
                        f"selisih ini terlebih dahulu (GET .../opening-balance/"
                        f"preview/), lalu kirim ulang permintaan ini dengan "
                        f"konfirmasi eksplisit untuk melanjutkan."
                    )
                plug_account = Account.resolve(
                    self.organization, AccountRoleMapping.resolve(self.organization, AccountRole.OPENING_BALANCE_EQUITY),
                )
                if total_debit > total_credit:
                    lines.append({
                        "account": plug_account, "debit": None, "credit": variance,
                        "description": "Selisih saldo awal — Ekuitas Saldo Awal",
                    })
                else:
                    lines.append({
                        "account": plug_account, "debit": variance, "credit": None,
                        "description": "Selisih saldo awal — Ekuitas Saldo Awal",
                    })

            entry = JournalEntry.post(
                organization=self.organization,
                posting_date=self.start_date,
                source=JournalEntry.Source.OPENING_BALANCE,
                memo=f"Saldo awal — {self.organization.name}",
                created_by=posted_by,
                lines=lines,
            )

            self.status = self.Status.POSTED
            self.journal_entry = entry
            self.posted_at = timezone.now()
            self.posted_by = posted_by
            self.save(update_fields=["status", "journal_entry", "posted_at", "posted_by"])

        return entry

    @property
    def is_opening_position_resolved(self) -> bool:
        """
        17 Sep 2026 — Brand-New Workshop Readiness, Pillar 2. The one
        real, shared answer to "has this org's opening position been
        dealt with at all" — POSTED (a real opening balance exists),
        OR explicitly confirmed zero (a genuinely new business with
        nothing to enter). An empty DRAFT session with neither is
        NOT resolved — that's the real, previously-indistinguishable
        "hasn't finished yet" state this whole feature exists to
        catch. Used directly by
        apps.accounting.services.readiness — kept here, on the model
        itself, so the one real definition of "resolved" can never
        drift between the model and the readiness service that reads
        it.
        """
        return self.status == self.Status.POSTED or self.confirmed_zero_at is not None

    def confirm_zero(self, *, confirmed_by=None):
        """
        17 Sep 2026 — Brand-New Workshop Readiness, Pillar 2. The one
        real, explicit action for a genuinely new business with no
        real opening position at all — Chris's own confirmed
        distinction from simply leaving this session empty, which
        looks identical to a migrating shop who hasn't finished data
        entry yet.

        Only valid while DRAFT (same "already posted, nothing left
        to confirm" reasoning post() itself already enforces) and
        genuinely empty across every real line category — a session
        with real lines already entered has a real, non-zero opening
        position by definition; confirming "zero" over that would be
        confirming something false, not a harmless formality. The
        person must clear those lines first, or post the real
        opening balance instead — this method deliberately does not
        silently discard real data entered in good faith.
        """
        from django.utils import timezone

        if self.status != self.Status.DRAFT:
            raise ValueError("Sesi saldo awal ini sudah pernah diposting — konfirmasi nihil tidak relevan lagi.")
        if self.confirmed_zero_at is not None:
            raise ValueError("Saldo awal sudah pernah dikonfirmasi nihil sebelumnya.")

        has_any_line = (
            self.cash_lines.exists() or self.part_lines.exists() or self.asset_lines.exists()
            or self.receivable_lines.exists() or self.payable_lines.exists() or self.other_lines.exists()
        )
        if has_any_line:
            raise ValueError(
                "Sesi saldo awal ini memiliki data yang sudah dimasukkan — tidak bisa "
                "dikonfirmasi sebagai nihil. Hapus semua baris terlebih dahulu, atau "
                "lengkapi dan posting saldo awal yang sebenarnya."
            )

        self.confirmed_zero_at = timezone.now()
        self.confirmed_zero_by = confirmed_by
        self.save(update_fields=["confirmed_zero_at", "confirmed_zero_by"])

    @classmethod
    def ensure_zero_opening_position(cls, *, organization, start_date, confirmed_by=None):
        """
        28 Sep 2026 — the one real entry point for "this workshop is new, it has
        no opening position to record", used by OrganizationOnboardingComplete
        View when a shop finishes onboarding as a Bengkel Baru.

        Real gap this closes: that endpoint used to confirm zero ONLY when no
        session existed at all, and left any existing session untouched — on
        the assumption that an existing session was always already POSTED. It
        isn't: an empty DRAFT is easy to create (open Saldo Awal, click "Isi
        Saldo Awal", go back, choose Bengkel Baru), and is_opening_position_
        resolved is False for it — so onboarding_completed flipped to True
        while the readiness gate still answered OPENING_BALANCE_NOT_RESOLVED:
        a shop that "finished" onboarding and was blocked on its very first
        transaction.

        Cases (a session is unique per organization, so a stale draft can
        never simply be replaced by a new one — it has to be resolved):
          - no session yet                 -> create it, confirm zero (as before)
          - already resolved               -> left completely untouched: POSTED
                                              (a real opening balance) or already
                                              confirmed zero
          - DRAFT, no lines, unresolved    -> confirm zero  (the new case)
          - DRAFT with real lines entered  -> confirm_zero() raises its own
                                              ValueError, propagated unchanged.
                                              Never discards data entered in good
                                              faith — same rule confirm_zero()
                                              itself already states.
        Returns the session.
        """
        session = cls.objects.filter(organization=organization).first()
        if session is None:
            session = cls.objects.create(organization=organization, start_date=start_date)
        if session.is_opening_position_resolved:
            return session
        session.confirm_zero(confirmed_by=confirmed_by)
        return session

class OpeningBalanceCashLine(TenantScopedModel):
    ACCOUNT_CHOICES = [("1001", "Kas"), ("1101", "Bank")]

    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="cash_lines",
        verbose_name="Sesi Saldo Awal",
    )
    account_code = models.CharField(max_length=10, choices=ACCOUNT_CHOICES, verbose_name="Akun")
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Jumlah")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Cash Line"
        verbose_name_plural  = "Opening Balance Cash Lines"
        unique_together      = [("session", "account_code")]

    def __str__(self):
        return f"{self.account_code} — {self.amount}"

    def _resolve_organization(self):
        return self.session.organization


class OpeningBalancePartLine(TenantScopedModel):
    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="part_lines",
        verbose_name="Sesi Saldo Awal",
    )
    part_name = models.CharField(max_length=200, verbose_name="Nama Part")
    sku       = models.CharField(max_length=50, blank=True, verbose_name="Kode/SKU")
    unit      = models.CharField(max_length=20, default="pcs", verbose_name="Satuan")
    quantity  = models.DecimalField(max_digits=10, decimal_places=2, verbose_name="Jumlah")
    cost_price = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Harga Pokok Awal")
    part = models.ForeignKey(
        "inventory.Part", on_delete=models.PROTECT, null=True, blank=True,
        related_name="opening_balance_line", verbose_name="Part (setelah diposting)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Part Line"
        verbose_name_plural  = "Opening Balance Part Lines"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.part_name} × {self.quantity} @ {self.cost_price}"

    def _resolve_organization(self):
        return self.session.organization


class OpeningBalanceAssetLine(TenantScopedModel):
    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="asset_lines",
        verbose_name="Sesi Saldo Awal",
    )
    name = models.CharField(max_length=200, verbose_name="Nama Aset")
    current_book_value = models.DecimalField(
        max_digits=12, decimal_places=2, verbose_name="Nilai Buku Saat Ini",
        help_text="Nilai aset SAAT INI, bukan harga beli aslinya — berapa nilai aset ini hari ini.",
    )
    remaining_useful_life_months = models.PositiveIntegerField(
        verbose_name="Sisa Umur Manfaat (Bulan)",
        help_text="Berapa bulan lagi aset ini diperkirakan masih bisa dipakai, mulai dari sekarang.",
    )
    asset = models.ForeignKey(
        Asset, on_delete=models.PROTECT, null=True, blank=True,
        related_name="opening_balance_line", verbose_name="Aset (setelah diposting)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Asset Line"
        verbose_name_plural  = "Opening Balance Asset Lines"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.name} — nilai buku {self.current_book_value}"

    def _resolve_organization(self):
        return self.session.organization


class OpeningBalanceReceivable(TenantScopedModel):
    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="receivable_lines",
        verbose_name="Sesi Saldo Awal",
    )
    customer = models.ForeignKey(
        "service.Customer", on_delete=models.PROTECT, related_name="opening_balance_receivables",
        verbose_name="Pelanggan",
    )
    balance_due = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Saldo Piutang")
    due_date    = models.DateField(null=True, blank=True, verbose_name="Jatuh Tempo")
    reference   = models.CharField(max_length=100, blank=True, verbose_name="Referensi")
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Receivable"
        verbose_name_plural  = "Opening Balance Receivables"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.customer.name} — {self.balance_due}"

    def _resolve_organization(self):
        return self.session.organization


class OpeningBalancePayable(TenantScopedModel):
    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="payable_lines",
        verbose_name="Sesi Saldo Awal",
    )
    supplier = models.ForeignKey(
        "purchasing.Supplier", on_delete=models.PROTECT, related_name="opening_balance_payables",
        verbose_name="Supplier",
    )
    balance_due = models.DecimalField(max_digits=12, decimal_places=2, verbose_name="Saldo Utang")
    due_date    = models.DateField(null=True, blank=True, verbose_name="Jatuh Tempo")
    reference   = models.CharField(max_length=100, blank=True, verbose_name="Referensi")
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Payable"
        verbose_name_plural  = "Opening Balance Payables"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.supplier.name} — {self.balance_due}"

    def _resolve_organization(self):
        return self.session.organization


class OpeningBalanceOtherLine(TenantScopedModel):
    class Side(models.TextChoices):
        DEBIT  = "debit", "Debit"
        CREDIT = "credit", "Kredit"

    id      = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        OpeningBalanceSession, on_delete=models.CASCADE, related_name="other_lines",
        verbose_name="Sesi Saldo Awal",
    )
    account_code = models.CharField(max_length=10, verbose_name="Kode Akun")
    side   = models.CharField(max_length=10, choices=Side.choices, verbose_name="Sisi")
    amount = models.DecimalField(max_digits=14, decimal_places=2, verbose_name="Jumlah")
    description = models.CharField(max_length=255, blank=True, verbose_name="Keterangan")
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Opening Balance Other Line"
        verbose_name_plural  = "Opening Balance Other Lines"
        ordering             = ["created_at"]

    def __str__(self):
        return f"{self.account_code} {self.side} {self.amount}"

    def _resolve_organization(self):
        return self.session.organization
