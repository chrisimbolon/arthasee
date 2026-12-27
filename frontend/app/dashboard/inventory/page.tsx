"use client";
// =============================================================================
// === frontend/app/dashboard/inventory/page.tsx ===
// Sprint 7 base + real ledger-consistency margin visibility, 24 Aug
// 2026 (Made's own real WhatsApp request, via Sansan's review).
// "Harga Satuan" split into "Harga Beli (HPP)" and "Harga Jual",
// plus a real Margin % column — the honest business need this was
// actually for: catching a part accidentally priced below cost, not
// just a cosmetic table change.
//
// 11 Dec 2026 — Spare Parts & Jasa. Made looked for jasa on this page (to him
// both are what the shop sells), so Daftar Jasa moved here from Pengaturan as
// a second tab. InventoryPage (bottom of this file) is now the shell: title +
// tabs, with the tab in the URL (?tab=jasa). PartsTab is the former page body,
// unchanged apart from its header row. The Jasa tab is
// components/service/ServiceItemsPanel.tsx.
//
// 12 Dec 2026 — "Stok Perlu Diisi". The part form picks a Tingkat Peringatan
// Stok (Mahal / Sedang / Cepat Habis / Atur sendiri / Tidak distok) instead
// of a bare Stok Minimum; the list shows each part's tier and threshold, and
// "Habis"/"Menipis" come from the backend's alert_threshold (one rule, in
// apps/inventory/stock_alerts.py). ?stok=perlu-diisi opens the list filtered,
// which is where the Ringkasan card links.
// =============================================================================
import {
  Supplier,
  SupplierPartCode, supplierPartCodesApi,
  suppliersApi,
} from "@/lib/api/purchasing";
import {
  FluidBrand, ItemType, Part,
  PartFieldChange,
  partsApi, ReorderCadence, serviceItemsApi, StockAdjustment,
  stockAdjustmentsApi, StockAlertLevel, StockMovement, StockSummary, VehicleBrand, ViscosityGrade
} from "@/lib/api/service";
import { organizationsApi } from "@/lib/api/organizations";
import {
  STOCK_ALERT_CHIP, STOCK_ALERT_LABELS, STOCK_ALERT_LEVELS, stockAlertState, thresholdLabel,
} from "@/lib/stockAlerts";
import Link from "next/link";
import {
  AlertTriangle, ClipboardList, Clock, History, Loader2, Package, Pencil, Plus, X,
} from "lucide-react";
import RupiahInput, { toRupiahValue } from "@/components/form/RupiahInput";
import GroupPriceFields, { changedGroupPrices, GroupPriceDraft, groupPriceDraft } from "@/components/inventory/GroupPriceFields";
import { usePriceGroups } from "@/lib/api/priceGroups";
import FitmentChips from "@/components/inventory/FitmentChips";
import FitmentEditor from "@/components/inventory/FitmentEditor";
import { vehicleCatalogApi, VehicleCatalog } from "@/lib/api/service";
import {
  draftProblem, draftsFrom, draftsToInput, FitmentDraft, fitmentChanged,
} from "@/lib/fitment";
import ServiceItemsPanel from "@/components/service/ServiceItemsPanel";
import { useRouter, useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useMemo, useRef, useState } from "react";

function toNumber(value: string): number {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : 0;
}

function formatRupiah(value: string | number): string {
  const n = typeof value === "string" ? toNumber(value) : value;
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(n);
}

// ── Sprint 7, Task 7.1: taxonomy label maps — mirrors the backend's
// TextChoices display labels exactly (apps/inventory/models.py) ────

const ITEM_TYPE_LABELS: Record<ItemType, string> = {
  SPARE_PART: "Spare Part",
  FLUID: "Fluida",
};

const FLUID_BRAND_LABELS: Record<Exclude<FluidBrand, "">, string> = {
  SHELL: "Shell", CASTROL: "Castrol", REPSOL: "Repsol",
  FASTRON: "Fastron", PERTAMINA_MEDITRAN: "Pertamina Meditran",
};

const VISCOSITY_LABELS: Record<Exclude<ViscosityGrade, "">, string> = {
  "10W-40": "10W-40", "5W-30": "5W-30",
  SAE_90: "Oli 90 (SAE 90)", SAE_140: "Oli 140 (SAE 140)",
};

const CADENCE_LABELS: Record<Exclude<ReorderCadence, "">, string> = {
  HARIAN: "Harian", MINGGUAN: "Mingguan",
  BULANAN: "Bulanan", TIGA_BULANAN: "3 Bulanan",
};

// ── 12 Dec 2026: "Habis" / "Menipis" ───────────────────────────────
// No copy of the alert rule here: the backend sends each part's
// alert_threshold, and stockAlertState() (lib/stockAlerts.ts) compares the
// part's current stock with it. The old "HARIAN never alerts" exception that
// lived here is retired; "Tidak distok" (alert_threshold = null) replaces it.

function isOutOfStock(p: Part): boolean {
  return stockAlertState(p) === "out";
}

function isLowStock(p: Part): boolean {
  return stockAlertState(p) === "low";
}

// ── 24 Aug 2026: real margin visibility, Made's own stated need ───
// Deliberately returns null when cost_price is 0 — that means "no
// real GRN yet," not "free." Computing a margin against 0 would show
// a fake 100%, actively misleading (looks like pure profit when the
// real cost is genuinely unknown). null renders as "—" everywhere
// this is used, same honest-blank discipline as Kategori/Frekuensi.

function marginPercent(part: Part): number | null {
  const cost = toNumber(part.cost_price);
  const price = toNumber(part.unit_price);
  if (cost <= 0 || price <= 0) return null;
  return ((price - cost) / price) * 100;
}

// ── Supplier Part Code section — real multi-supplier reality.
// Only rendered when editing an EXISTING part (a brand-new part has
// no id yet to attach codes to). Self-contained: fetches its own
// suppliers list and existing codes, doesn't rely on the parent page
// having fetched either. ─────────────────────────────────────────

function SupplierCodesSection({ part }: { part: Part }) {
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [codes, setCodes] = useState<SupplierPartCode[]>([]);
  const [loading, setLoading] = useState(true);
  const [newSupplierId, setNewSupplierId] = useState("");
  const [newSku, setNewSku] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    Promise.all([suppliersApi.list(), supplierPartCodesApi.list(part.id)])
      .then(([s, c]) => { setSuppliers(s); setCodes(c); })
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, [part.id]);

  const handleAdd = async () => {
    if (!newSupplierId || !newSku.trim()) return;
    setSaving(true); setError(null);
    try {
      await supplierPartCodesApi.set(part.id, { supplier: newSupplierId, supplier_sku: newSku.trim() });
      setNewSupplierId(""); setNewSku("");
      load();
    } catch {
      setError("Gagal menyimpan kode supplier.");
    } finally {
      setSaving(false);
    }
  };

  const availableSuppliers = suppliers.filter((s) => !codes.some((c) => c.supplier === s.id));

  return (
    <div style={{ borderTop: "1px solid var(--line)", paddingTop: 14, marginBottom: 20 }}>
      <label className="label">Kode Supplier</label>
      <p style={{ fontSize: 12, color: "var(--steel)", marginBottom: 10 }}>
        Kode/SKU part ini menurut masing-masing supplier — membantu mencocokkan dengan surat jalan saat menerima barang.
      </p>
      {loading ? (
        <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />
      ) : (
        <>
          {codes.length > 0 && (
            <div style={{ marginBottom: 10 }}>
              {codes.map((c) => (
                <div key={c.id} style={{ display: "flex", justifyContent: "space-between", fontSize: 13, padding: "6px 0", borderBottom: "1px solid var(--line)" }}>
                  <span>{c.supplier_name}</span>
                  <span className="mono" style={{ color: "var(--steel)" }}>{c.supplier_sku}</span>
                </div>
              ))}
            </div>
          )}
          {error && <div style={{ fontSize: 12, color: "var(--danger)", marginBottom: 8 }}>{error}</div>}
          {availableSuppliers.length > 0 ? (
            <div style={{ display: "flex", gap: 8 }}>
              <select className="input" style={{ flex: 1 }} value={newSupplierId} onChange={(e) => setNewSupplierId(e.target.value)}>
                <option value="">Pilih supplier…</option>
                {availableSuppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
              <input className="input" style={{ flex: 1 }} placeholder="Kode part" value={newSku} onChange={(e) => setNewSku(e.target.value)} />
              <button type="button" className="btn-ghost" disabled={!newSupplierId || !newSku.trim() || saving} onClick={handleAdd}>
                {saving ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> : "Tambah"}
              </button>
            </div>
          ) : suppliers.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--steel-lt)" }}>Belum ada supplier tercatat.</div>
          ) : (
            <div style={{ fontSize: 12, color: "var(--steel-lt)" }}>Semua supplier sudah memiliki kode untuk part ini.</div>
          )}
        </>
      )}
    </div>
  );
}

// ── 12 Dec 2026: Tingkat Peringatan Stok picker ────────────────────
// Five radio cards. The three tier cards show the shop's own numbers
// (Pengaturan -> Peringatan Stok); until those load, they show the defaults.
// "Atur sendiri" reveals this part's own Stok Minimum field.

type TierNumbers = { MAHAL: string; SEDANG: string; CEPAT_HABIS: string };
const DEFAULT_TIER_NUMBERS: TierNumbers = { MAHAL: "0", SEDANG: "2", CEPAT_HABIS: "5" };

function tierHint(level: StockAlertLevel, numbers: TierNumbers): string {
  switch (level) {
    case "MAHAL":
    case "SEDANG":
    case "CEPAT_HABIS": {
      const label = thresholdLabel(numbers[level]);
      return label === "saat habis" ? "saat stok habis" : `stok ${label}`;
    }
    case "CUSTOM":
      return "angka khusus part ini";
    case "NOT_STOCKED":
      return "dibeli saat ada pekerjaan — tanpa peringatan";
  }
}

function StockAlertPicker({
  value, minimumStock, unit, onChange, onMinimumStockChange,
}: {
  value: StockAlertLevel;
  minimumStock: string;
  unit: string;
  onChange: (level: StockAlertLevel) => void;
  onMinimumStockChange: (value: string) => void;
}) {
  const [numbers, setNumbers] = useState<TierNumbers>(DEFAULT_TIER_NUMBERS);

  useEffect(() => {
    organizationsApi.mine().then((res) => {
      if (!res) return;
      const o = res.organization;
      setNumbers({ MAHAL: o.stock_alert_mahal, SEDANG: o.stock_alert_sedang, CEPAT_HABIS: o.stock_alert_cepat_habis });
    }).catch(() => undefined);
  }, []);

  return (
    <fieldset style={{ border: "none", margin: 0, padding: "14px 0 0", borderTop: "1px solid var(--line)", marginBottom: 14 }}>
      <legend className="label" style={{ padding: 0, marginBottom: 4 }}>Tingkat Peringatan Stok</legend>
      <p style={{ fontSize: 12, color: "var(--steel)", marginBottom: 10 }}>
        Kapan part ini muncul di Ringkasan sebagai &ldquo;Stok Perlu Diisi&rdquo;.
      </p>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: 8 }}>
        {STOCK_ALERT_LEVELS.map((level) => {
          const selected = value === level;
          return (
            <label key={level} style={{
              display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer",
              padding: selected ? "9px 10px" : "10px 11px", borderRadius: 7,
              border: selected ? "2px solid var(--rust)" : "1px solid var(--line)",
              background: selected ? "var(--rust-light)" : "var(--paper-3)",
            }}>
              <input type="radio" name="stock_alert_level" value={level} checked={selected}
                onChange={() => onChange(level)}
                style={{ width: 16, height: 16, marginTop: 2, accentColor: "var(--rust)", flexShrink: 0 }} />
              <span>
                <span style={{ display: "block", fontSize: 13.5, fontWeight: 700, color: selected ? "var(--rust-dark)" : "var(--ink)" }}>
                  {STOCK_ALERT_LABELS[level]}
                </span>
                <span style={{ fontSize: 12, color: selected ? "var(--rust-dark)" : "var(--steel)" }}>{tierHint(level, numbers)}</span>
              </span>
            </label>
          );
        })}
      </div>
      {value === "CUSTOM" && (
        <div style={{ marginTop: 12 }}>
          <label className="label" htmlFor="part-minimum-stock">Stok Minimum {unit && <span style={{ textTransform: "none", fontWeight: 400 }}>({unit})</span>}</label>
          <input id="part-minimum-stock" className="input mono" type="number" min={0} step="any" inputMode="decimal"
            value={minimumStock} onChange={(e) => onMinimumStockChange(e.target.value)} placeholder="0"
            style={{ maxWidth: 160 }} />
          <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 6 }}>
            Muncul di Stok Perlu Diisi saat stok sama dengan atau di bawah angka ini. 0 = hanya saat habis.
          </p>
        </div>
      )}
      <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 10 }}>
        Angka Mahal / Sedang / Cepat Habis berlaku untuk semua part dan diubah di{" "}
        <Link href="/dashboard/settings/stock-alerts" style={{ color: "var(--rust)" }}>Pengaturan → Peringatan Stok</Link>.
      </p>
    </fieldset>
  );
}

// ── Create/Edit part — one shared form, not two near-duplicates ───

function PartFormModal({
  editingPart, onClose, onSaved,
}: {
  editingPart?: Part | null;
  onClose: () => void;
  onSaved: (p: Part) => void;
}) {
  const isEdit = !!editingPart;
  const [form, setForm] = useState({
    name: editingPart?.name ?? "",
    sku: editingPart?.sku ?? "",
    unit: editingPart?.unit ?? "pcs",
    // 11 Dec 2026 — "250000.00" -> "250000" for RupiahInput; Number() reads both.
    unit_price: toRupiahValue(editingPart?.unit_price),
    // "5.00" -> "5" so the field reads naturally; Number() reads both.
    minimum_stock: editingPart ? String(toNumber(editingPart.minimum_stock)) : "",
    stock_alert_level: (editingPart?.stock_alert_level ?? "CUSTOM") as StockAlertLevel,
    item_type: (editingPart?.item_type ?? "SPARE_PART") as ItemType,
    vehicle_brand: (editingPart?.vehicle_brand ?? "") as VehicleBrand,
    fluid_brand: (editingPart?.fluid_brand ?? "") as FluidBrand,
    viscosity_grade: (editingPart?.viscosity_grade ?? "") as ViscosityGrade,
    reorder_cadence: (editingPart?.reorder_cadence ?? "") as ReorderCadence,
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // 12 Dec 2026 — "Cocok untuk kendaraan": the single Merk Kendaraan select
  // became FitmentEditor (brand -> model -> years, many rows), saved right
  // after the part itself. savedPart is the part as the
  // server last returned it: if the part saves but its fitment does not, a
  // second "Simpan" updates that part instead of creating a duplicate.
  const [savedPart, setSavedPart] = useState<Part | null>(editingPart ?? null);
  const [fitments, setFitments] = useState<FitmentDraft[]>(() => draftsFrom(editingPart?.fitments));
  const [catalog, setCatalog] = useState<VehicleCatalog | null>(null);
  const [catalogFailed, setCatalogFailed] = useState(false);
  const [showFitmentProblems, setShowFitmentProblems] = useState(false);
  const hasLegacyFitment = (editingPart?.fitments ?? []).some((f) => f.legacy);

  // 27 Dec 2026 — Golongan Harga: saved after the part, only what changed.
  const priceGroups = usePriceGroups();
  const [groupPrices, setGroupPrices] = useState<GroupPriceDraft>(() => groupPriceDraft(editingPart?.group_prices));

  const loadCatalog = async () => {
    try {
      setCatalog(await vehicleCatalogApi.get());
      setCatalogFailed(false);
    } catch {
      setCatalogFailed(true);
    }
  };
  useEffect(() => { loadCatalog(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const handleItemTypeChange = (value: ItemType) => {
    setForm((prev) => ({
      ...prev,
      item_type: value,
      vehicle_brand: value === "SPARE_PART" ? prev.vehicle_brand : "",
      fluid_brand: value === "FLUID" ? prev.fluid_brand : "",
      viscosity_grade: value === "FLUID" ? prev.viscosity_grade : "",
    }));
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const isSparePart = form.item_type === "SPARE_PART";
    const earliest = catalog?.earliest_year ?? 1950;
    const latest = catalog?.latest_year ?? new Date().getFullYear() + 1;
    if (isSparePart && fitments.some((d) => draftProblem(d, earliest, latest) !== null)) {
      setShowFitmentProblems(true);
      setError("Periksa baris Cocok untuk Kendaraan.");
      return;
    }
    setSaving(true); setError(null);
    let part: Part;
    try {
      const payload = {
        name: form.name, sku: form.sku, unit: form.unit,
        unit_price: Number(form.unit_price) || 0,
        minimum_stock: Number(form.minimum_stock) || 0,
        stock_alert_level: form.stock_alert_level,
        item_type: form.item_type,
        vehicle_brand: form.vehicle_brand,
        fluid_brand: form.fluid_brand,
        viscosity_grade: form.viscosity_grade,
        reorder_cadence: form.reorder_cadence,
      };
      part = savedPart
        ? await partsApi.update(savedPart.id, payload)
        : await partsApi.create(payload);
      setSavedPart(part);
    } catch {
      setError(isEdit ? "Gagal menyimpan perubahan part." : "Gagal menyimpan part.");
      setSaving(false);
      return;
    }
    // Fitment second, only when it changed: the part is safe either way.
    if (isSparePart && fitmentChanged(fitments, part.fitments)) {
      try {
        part = await partsApi.setFitments(part.id, draftsToInput(fitments));
        setSavedPart(part);
      } catch (err) {
        const messages = (err as { response?: { data?: { errors?: { fitments?: string[] } } } })
          ?.response?.data?.errors?.fitments;
        onSaved(part);
        setError(`Part tersimpan, tetapi kecocokan kendaraan belum: ${messages?.join(" ") || "coba simpan lagi."}`);
        setSaving(false);
        return;
      }
    }
    const changedPrices = changedGroupPrices(groupPrices, part.group_prices);
    if (priceGroups?.can_edit && Object.keys(changedPrices).length > 0) {
      try {
        part = await partsApi.setGroupPrices(part.id, changedPrices);
        setSavedPart(part);
      } catch (err) {
        const message = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
        onSaved(part);
        setError(`Part tersimpan, tetapi harga golongan belum: ${message ?? "coba simpan lagi."}`);
        setSaving(false);
        return;
      }
    }
    setSaving(false);
    onSaved(part);
    onClose();
  };

  // 24 Aug 2026 — real, read-only context shown right next to where
  // Made sets the selling price, so he can actually see current cost
  // while deciding a sensible margin. cost_price is system-derived
  // (see Part's own backend docstring) — never an input here.
  const editMargin = isEdit && editingPart ? marginPercent(editingPart) : null;

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100 }}>
      <div className="card" style={{ width: "min(560px, calc(100vw - 32px))", maxHeight: "88vh", overflowY: "auto", background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>{isEdit ? "Ubah Part" : "Tambah Part"}</h2>
          <button onClick={onClose} style={{ background: "none", border: "none", display: "flex" }}><X size={18} /></button>
        </div>
        {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: 14 }}>
            <label className="label">Nama Part</label>
            <input className="input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Busi, Filter Oli, Oli Mesin" />
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
            <div>
              <label className="label">SKU <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
              <input className="input" value={form.sku} onChange={(e) => setForm({ ...form, sku: e.target.value })} />
            </div>
            <div>
              <label className="label">Satuan</label>
              <select className="input" value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })}>
                <option value="pcs">pcs</option>
                <option value="liter">liter</option>
                <option value="set">set</option>
                <option value="botol">botol</option>
              </select>
            </div>
          </div>
          <div style={{ marginBottom: 6 }}>
            <label className="label" htmlFor="part-unit-price">Harga Jual</label>
            <RupiahInput id="part-unit-price" value={form.unit_price} onChange={(v) => setForm({ ...form, unit_price: v })} />
          </div>
          {isEdit && editingPart && (
            <div style={{ fontSize: 12, color: "var(--steel)", marginBottom: 14 }}>
              {toNumber(editingPart.cost_price) > 0 ? (
                <>
                  Harga Beli (HPP) saat ini: <strong className="mono">{formatRupiah(editingPart.cost_price)}</strong>
                  {editMargin !== null && (
                    <span style={{ color: editMargin < 0 ? "var(--danger)" : "var(--steel)" }}>
                      {" "}— margin {editMargin.toFixed(1)}%
                      {editMargin < 0 && " (JUAL DI BAWAH HARGA BELI)"}
                    </span>
                  )}
                  {" "}(dari GRN terakhir, tidak bisa diubah manual)
                </>
              ) : (
                "Belum ada data HPP — part ini belum pernah menerima GRN."
              )}
            </div>
          )}
          {!isEdit && (
            <p style={{ fontSize: 12, color: "var(--steel-lt)", marginBottom: 14 }}>
              Harga Beli (HPP) akan terisi otomatis setelah part ini menerima GRN pertamanya.
            </p>
          )}
          <GroupPriceFields
            settings={priceGroups} regular={form.unit_price}
            cost={editingPart ? toNumber(editingPart.cost_price) : 0}
            draft={groupPrices} onChange={setGroupPrices} disabled={saving}
          />
          <StockAlertPicker
            value={form.stock_alert_level}
            minimumStock={form.minimum_stock}
            unit={form.unit}
            onChange={(level) => setForm({ ...form, stock_alert_level: level })}
            onMinimumStockChange={(v) => setForm({ ...form, minimum_stock: v })}
          />

          <div style={{ borderTop: "1px solid var(--line)", paddingTop: 14, marginBottom: 14 }}>
            <label className="label">Jenis Item</label>
            <select className="input" value={form.item_type} onChange={(e) => handleItemTypeChange(e.target.value as ItemType)}>
              {(Object.keys(ITEM_TYPE_LABELS) as ItemType[]).map((key) => (
                <option key={key} value={key}>{ITEM_TYPE_LABELS[key]}</option>
              ))}
            </select>
          </div>

          {form.item_type === "SPARE_PART" ? (
            catalogFailed ? (
              <div style={{ fontSize: 12.5, color: "var(--danger)", marginBottom: 14 }}>
                Daftar kendaraan gagal dimuat — kecocokan tidak bisa diubah sekarang.{" "}
                <button type="button" className="btn-ghost" onClick={loadCatalog} style={{ fontSize: 12, padding: "2px 8px" }}>Coba lagi</button>
              </div>
            ) : (
              <FitmentEditor
                drafts={fitments}
                onChange={setFitments}
                catalog={catalog}
                onCatalogRefresh={loadCatalog}
                showProblems={showFitmentProblems}
                hasLegacy={hasLegacyFitment}
              />
            )
          ) : (
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 14 }}>
              <div>
                <label className="label">Merk Fluida <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
                <select className="input" value={form.fluid_brand} onChange={(e) => setForm({ ...form, fluid_brand: e.target.value as FluidBrand })}>
                  <option value="">Belum dipilih</option>
                  {(Object.keys(FLUID_BRAND_LABELS) as Exclude<FluidBrand, "">[]).map((key) => (
                    <option key={key} value={key}>{FLUID_BRAND_LABELS[key]}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="label">Tingkat Kekentalan <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
                <select className="input" value={form.viscosity_grade} onChange={(e) => setForm({ ...form, viscosity_grade: e.target.value as ViscosityGrade })}>
                  <option value="">Belum dipilih</option>
                  {(Object.keys(VISCOSITY_LABELS) as Exclude<ViscosityGrade, "">[]).map((key) => (
                    <option key={key} value={key}>{VISCOSITY_LABELS[key]}</option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <div style={{ marginBottom: 14 }}>
            <label className="label">Frekuensi Pengecekan <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
            <select className="input" value={form.reorder_cadence} onChange={(e) => setForm({ ...form, reorder_cadence: e.target.value as ReorderCadence })}>
              <option value="">Belum dipilih</option>
              {(Object.keys(CADENCE_LABELS) as Exclude<ReorderCadence, "">[]).map((key) => (
                <option key={key} value={key}>{CADENCE_LABELS[key]}</option>
              ))}
            </select>
            <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 6 }}>
              {/* 12 Dec 2026 — frequency no longer decides alerts (Tingkat Peringatan Stok does). */}
              Seberapa sering part ini dicek. Menentukan tab kategori tempat part ini muncul di
              halaman Spare Parts &amp; Fluids; tidak memengaruhi peringatan stok.
            </p>
          </div>

          {isEdit && editingPart && <SupplierCodesSection part={editingPart} />}

          <p style={{ fontSize: 12.5, color: "var(--steel)", marginBottom: 14 }}>
            {isEdit
              ? "Perubahan Tingkat Peringatan Stok tercatat di Riwayat Perubahan part ini."
              : "Stok awal dimulai dari 0 \u2014 gunakan \u201cTambah Stok\u201d setelah part dibuat untuk mencatat stok masuk pertama."}
          </p>
          <button className="btn-rust" type="submit" disabled={saving} style={{ width: "100%", justifyContent: "center" }}>
            {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
          </button>
        </form>
      </div>
    </div>
  );
}

// ── Stock adjustment — unchanged from Task 7.2 ────────────────────

function StockAdjustmentModal({ part, onClose, onAdjusted }: {
  part: Part; onClose: () => void; onAdjusted: (p: Part) => void;
}) {
  const [form, setForm] = useState<{ quantity_change: string; reason: StockAdjustment["reason"]; notes: string }>({
    quantity_change: "", reason: "restock", notes: "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true); setError(null);
    try {
      const signedQty = form.reason === "restock"
        ? Math.abs(Number(form.quantity_change))
        : -Math.abs(Number(form.quantity_change));
      const adjustment = await stockAdjustmentsApi.create(part.id, {
        quantity_change: signedQty, reason: form.reason, notes: form.notes,
      });
      onAdjusted({ ...part, current_stock: adjustment.resulting_stock });
      onClose();
    } catch {
      setError("Gagal menyimpan penyesuaian stok.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100 }}>
      <div className="card" style={{ width: 420, background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>Sesuaikan Stok</h2>
          <button onClick={onClose} style={{ background: "none", border: "none", display: "flex" }}><X size={18} /></button>
        </div>
        <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 18 }}>
          {part.name} — stok saat ini: <span className="mono">{part.current_stock} {part.unit}</span>
        </p>
        {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: 14 }}>
            <label className="label">Alasan</label>
            <select className="input" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value as StockAdjustment["reason"] })}>
              <option value="restock">Restock / Pembelian (+)</option>
              <option value="correction">Koreksi Stok (−)</option>
              <option value="damage">Rusak / Hilang (−)</option>
            </select>
          </div>
          <div style={{ marginBottom: 14 }}>
            <label className="label">Jumlah</label>
            <input className="input" type="number" min={0} step="0.01" required value={form.quantity_change} onChange={(e) => setForm({ ...form, quantity_change: e.target.value })} />
          </div>
          <div style={{ marginBottom: 20 }}>
            <label className="label">Catatan <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
            <input className="input" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          </div>
          <button className="btn-rust" type="submit" disabled={saving} style={{ width: "100%", justifyContent: "center" }}>
            {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
          </button>
        </form>
      </div>
    </div>
  );
}

// ── Movement history — unchanged from Task 7.2 ─────────────────────

function MovementHistoryModal({ part, onClose }: { part: Part; onClose: () => void }) {
  const [movements, setMovements] = useState<StockMovement[] | null>(null);

  useEffect(() => {
    partsApi.movements(part.id).then(setMovements);
  }, [part.id]);

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100 }}>
      <div className="card" style={{ width: 460, maxHeight: "78vh", overflowY: "auto", background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>Riwayat Pergerakan</h2>
          <button onClick={onClose} style={{ background: "none", border: "none", display: "flex" }}><X size={18} /></button>
        </div>
        <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 18 }}>{part.name}</p>

        {movements === null ? (
          <div style={{ textAlign: "center", padding: 24 }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
        ) : movements.length === 0 ? (
          <div style={{ textAlign: "center", padding: 24, color: "var(--steel)", fontSize: 13 }}>Belum ada pergerakan tercatat.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {movements.map((m, i) => {
              const qty = toNumber(m.quantity_change);
              const hasCost = m.unit_cost !== null && m.unit_cost !== undefined && toNumber(String(m.unit_cost)) > 0;
              return (
                <div key={i} style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", borderBottom: "1px solid var(--line)", paddingBottom: 10 }}>
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600 }}>{m.reason}</div>
                    <div style={{ fontSize: 11.5, color: "var(--steel)" }}>{new Date(m.date).toLocaleString("id-ID")}</div>
                    {m.notes && <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 2 }}>{m.notes}</div>}
                  </div>
                  <div style={{ textAlign: "right", flexShrink: 0 }}>
                    <span className="mono" style={{ fontWeight: 700, color: qty >= 0 ? "var(--workshop)" : "var(--danger)" }}>
                      {qty >= 0 ? "+" : ""}{m.quantity_change}
                    </span>
                    {/* 26 Aug 2026 — real per-purchase price, when
                        known. Only shown for a restock that actually
                        traces back to a real GRN/Quick Purchase — a
                        manual "Sesuaikan Stok" restock has no price
                        to show, and correctly shows none, rather
                        than a guessed or blank-looking number. */}
                    {hasCost && (
                      <div className="mono" style={{ fontSize: 11, color: "var(--steel)", marginTop: 2 }}>
                        @ {formatRupiah(m.unit_cost as string | number)}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function formatFieldChangeAt(iso: string): string {
  return new Date(iso).toLocaleString("id-ID", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function FieldChangeHistoryModal({ part, onClose }: { part: Part; onClose: () => void }) {
  const [changes, setChanges] = useState<PartFieldChange[] | null>(null);

  useEffect(() => {
    partsApi.history(part.id).then(setChanges);
  }, [part.id]);

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100 }}>
      <div className="card" style={{ width: 460, maxHeight: "78vh", overflowY: "auto", background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>Riwayat Perubahan</h2>
          <button onClick={onClose} style={{ background: "none", border: "none", display: "flex" }}><X size={18} /></button>
        </div>
        <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 18 }}>{part.name}</p>

        {changes === null ? (
          <div style={{ textAlign: "center", padding: 24 }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
        ) : changes.length === 0 ? (
          <div style={{ textAlign: "center", padding: 24, color: "var(--steel)", fontSize: 13 }}>Belum ada perubahan tercatat.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {changes.map((change) => (
              <div key={change.id} style={{ borderBottom: "1px solid var(--line)", paddingBottom: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 6 }}>
                  <span style={{ fontSize: 13, fontWeight: 600 }}>{change.field_label}</span>
                  <span style={{ fontSize: 11, color: "var(--steel)" }}>{formatFieldChangeAt(change.changed_at)}</span>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, marginBottom: 6, flexWrap: "wrap" }}>
                  <span style={{ color: "var(--danger)", textDecoration: "line-through" }}>
                    {change.old_value || "(kosong)"}
                  </span>
                  <span style={{ color: "var(--steel)" }}>→</span>
                  <span style={{ color: "var(--workshop)", fontWeight: 600 }}>
                    {change.new_value || "(kosong)"}
                  </span>
                </div>
                <div style={{ fontSize: 11.5, color: "var(--steel)" }}>
                  Diubah oleh {change.changed_by_name ?? "Sistem"}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

// ── Stock summary row — unchanged from Task 7.2 ────────────────────

function StockSummaryRow({ data }: { data: StockSummary | null }) {
  if (!data) {
    return (
      <div className="card" style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: 32, color: "var(--steel)", marginBottom: 18 }}>
        <Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} />
      </div>
    );
  }
  return (
    <div style={{ marginBottom: 18 }}>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 12 }}>
        <div className="card" style={{ padding: 16 }}>
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 6 }}>Total Part</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 700 }}>{data.total_parts}</div>
        </div>
        <div className="card" style={{ padding: 16 }}>
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 6 }}>Nilai Stok</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 700 }}>{formatRupiah(data.total_stock_value)}</div>
        </div>
        <div className="card" style={{ padding: 16 }}>
          <div style={{ fontSize: 11.5, color: "var(--hazard-dark)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 6 }}>Stok Menipis</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: "var(--hazard-dark)" }}>{data.low_stock_count}</div>
        </div>
        <div className="card" style={{ padding: 16 }}>
          <div style={{ fontSize: 11.5, color: "var(--danger)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 6 }}>Stok Habis</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 700, color: "var(--danger)" }}>{data.out_of_stock_count}</div>
        </div>
      </div>
      <div style={{ fontSize: 11.5, color: "var(--steel-lt)", marginTop: 8 }}>{data.total_stock_value_basis}</div>
    </div>
  );
}

// ── Category cell — brand/viscosity summary for one row ───────────

function CategoryCell({ part }: { part: Part }) {
  if (part.item_type === "FLUID") {
    const brand = part.fluid_brand ? FLUID_BRAND_LABELS[part.fluid_brand] : null;
    const grade = part.viscosity_grade ? VISCOSITY_LABELS[part.viscosity_grade] : null;
    if (!brand && !grade) return <span style={{ color: "var(--steel-lt)" }}>—</span>;
    return <span>{[brand, grade].filter(Boolean).join(" • ")}</span>;
  }
  // 12 Dec 2026 — spare parts show what they fit (first two, then "+N").
  return part.fitments?.length
    ? <FitmentChips fitments={part.fitments} max={2} />
    : <span style={{ color: "var(--steel-lt)" }}>—</span>;
}

// ── Page shell ─────────────────────────────────────────────────────

// 11 Dec 2026 — formerly the default export InventoryPage; now the "Spare
// Parts & Fluids" tab. onCountChange feeds the tab badge.
function PartsTab({ onCountChange }: { onCountChange?: (count: number) => void }) {
  const router = useRouter();
  // 12 Dec 2026 — the Ringkasan "Stok Perlu Diisi" card links here with
  // ?stok=perlu-diisi, which opens the list already filtered.
  const searchParams = useSearchParams();
  const [parts, setParts] = useState<Part[]>([]);
  const [summary, setSummary] = useState<StockSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [activeTab, setActiveTab] = useState<"ALL" | "HARIAN" | "MINGGUAN" | "BULANAN" | "TIGA_BULANAN" | "UNSET">("ALL");
  const [lowStockOnly, setLowStockOnly] = useState(searchParams.get("stok") === "perlu-diisi");
  const [showForm, setShowForm] = useState(false);
  const [editingPart, setEditingPart] = useState<Part | null>(null);
  const [adjustingPart, setAdjustingPart] = useState<Part | null>(null);
  const [historyPart, setHistoryPart] = useState<Part | null>(null);
  const [fieldHistoryPart, setFieldHistoryPart] = useState<Part | null>(null);

  const CADENCE_TABS: { key: typeof activeTab; label: string }[] = [
    { key: "ALL", label: "Semua" },
    { key: "HARIAN", label: "Harian" },
    { key: "MINGGUAN", label: "Mingguan" },
    { key: "BULANAN", label: "Bulanan" },
    { key: "TIGA_BULANAN", label: "3 Bulanan" },
    { key: "UNSET", label: "Belum Dikategorikan" },
  ];

  const loadAll = () => {
    setLoading(true);
    partsApi.list().then(setParts).finally(() => setLoading(false));
  };

  useEffect(() => { loadAll(); }, []);

  // 12 Dec 2026 — ?edit=<part id> (from Penerimaan Barang's "Atur
  // kecocokan") opens that part's form once the list has loaded.
  const editParamHandled = useRef(false);
  useEffect(() => {
    if (editParamHandled.current || loading) return;
    const editId = searchParams.get("edit");
    if (!editId) return;
    editParamHandled.current = true;
    const target = parts.find((p) => p.id === editId);
    if (target) setEditingPart(target);
  }, [loading, parts]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { partsApi.stockSummary().then(setSummary); }, []);

  const visibleParts = useMemo(() => {
    let result = parts;
    if (activeTab === "UNSET") {
      result = result.filter((p) => !p.reorder_cadence);
    } else if (activeTab !== "ALL") {
      result = result.filter((p) => p.reorder_cadence === activeTab);
    }
    if (lowStockOnly) {
      result = result.filter((p) => isOutOfStock(p) || isLowStock(p));
    }
    return result;
  }, [parts, activeTab, lowStockOnly]);

  const refreshSummary = () => partsApi.stockSummary().then(setSummary);

  // The badge uses the same figure as the Total Part card, so they never disagree.
  useEffect(() => {
    if (summary) onCountChange?.(summary.total_parts);
  }, [summary]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div>
      {/* 11 Dec 2026 — the page title moved up to InventoryPage, shared by both tabs. */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 18 }}>
        <p style={{ color: "var(--steel)", fontSize: 14 }}>{visibleParts.length} part {lowStockOnly ? "perlu diisi" : "tercatat"}</p>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            className="btn-ghost"
            style={{ display: "flex", alignItems: "center", gap: 6 }}
            onClick={() => {
              const cadenceHint = activeTab !== "ALL" && activeTab !== "UNSET" ? `?cadence=${activeTab}` : "";
              router.push(`/dashboard/inventory/stock-opname${cadenceHint}`);
            }}
          >
            <ClipboardList size={16} /> Mulai Stock Opname
          </button>
          <button className="btn-rust" onClick={() => setShowForm(true)}><Plus size={16} /> Tambah Part</button>
        </div>
      </div>

      <StockSummaryRow data={summary} />

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
        {CADENCE_TABS.map((tab) => (
          <button
            key={tab.key}
            onClick={() => setActiveTab(tab.key)}
            className={activeTab === tab.key ? "btn-rust" : "btn-ghost"}
            style={{ fontSize: 13 }}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div style={{ display: "flex", gap: 8, marginBottom: 18 }}>
        <button
          onClick={() => setLowStockOnly((prev) => !prev)}
          className={lowStockOnly ? "btn-rust" : "btn-ghost"}
          style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}
        >
          <AlertTriangle size={14} /> Stok Perlu Diisi
        </button>
      </div>

      <div className="card" style={{ padding: 0, overflow: "auto" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
        ) : (
          // 14 Dec 2026 — .inv-table: tighter cells, alert threshold under its
          // chip, row actions in two lines — the table fits a ~1000 px page
          // (MacBook window with the icon rail) without scrolling sideways.
          <table className="data-table inv-table">
            <thead>
              <tr>
                <th>Nama</th><th>SKU</th><th>Kategori</th><th>Frekuensi</th><th>Stok</th><th>Peringatan</th>
                <th>Harga Beli (HPP)</th><th>Harga Jual</th><th>Margin</th><th></th>
              </tr>
            </thead>
            <tbody>
              {visibleParts.map((p) => {
                const isOut = isOutOfStock(p);
                const isLow = isLowStock(p);
                const margin = marginPercent(p);
                const hasCost = toNumber(p.cost_price) > 0;
                return (
                  <tr key={p.id}>
                    {/* 14 Dec 2026 — flex on an inner span, not on the <td>: a flex
                        <td> stops being a table cell and its row line came out short. */}
                    <td><span style={{ display: "flex", alignItems: "center", gap: 8 }}><Package size={14} style={{ color: "var(--steel)", flexShrink: 0 }} />{p.name}</span></td>
                    <td className="mono" style={{ fontSize: 13, color: "var(--steel)" }}>{p.sku || "—"}</td>
                    <td style={{ fontSize: 13 }}><CategoryCell part={p} /></td>
                    <td style={{ fontSize: 13, color: "var(--steel)" }}>
                      {p.reorder_cadence ? CADENCE_LABELS[p.reorder_cadence] : <span style={{ color: "var(--steel-lt)" }}>—</span>}
                    </td>
                    <td className="mono">
                      {p.current_stock} {p.unit}
                      {isOut && <span className="pill due" style={{ marginLeft: 8, fontSize: 11 }}>Habis</span>}
                      {isLow && <span className="pill due" style={{ marginLeft: 8, fontSize: 11 }}>Menipis</span>}
                    </td>
                    <td style={{ fontSize: 12.5, whiteSpace: "nowrap" }}>
                      {/* 12 Dec 2026 — tier chip + the threshold it alerts at. */}
                      <span style={{
                        ...STOCK_ALERT_CHIP[p.stock_alert_level],
                        borderRadius: 99, padding: "2px 8px", fontWeight: 600,
                        border: p.stock_alert_level === "NOT_STOCKED" ? "1px solid var(--line)" : undefined,
                      }}>
                        {STOCK_ALERT_LABELS[p.stock_alert_level] ?? p.stock_alert_level}
                      </span>
                      {p.alert_threshold !== null && (
                        <span className="mono" style={{ display: "block", marginTop: 5, color: "var(--steel)" }}>
                          {thresholdLabel(p.alert_threshold)}
                        </span>
                      )}
                    </td>
                    <td className="mono" style={{ color: hasCost ? undefined : "var(--steel-lt)" }}>
                      {hasCost ? formatRupiah(p.cost_price) : "—"}
                    </td>
                    <td className="mono">{formatRupiah(p.unit_price)}</td>
                    <td className="mono" style={{ color: margin === null ? "var(--steel-lt)" : margin < 0 ? "var(--danger)" : "var(--workshop)" }}>
                      {margin === null ? "—" : `${margin.toFixed(1)}%`}
                    </td>
                    <td>
                      <div className="inv-actions">
                        <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 8px" }} onClick={() => setEditingPart(p)} title="Ubah Part">
                          <Pencil size={13} />
                        </button>
                        <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 8px" }} onClick={() => setHistoryPart(p)} title="Riwayat Pergerakan">
                          <Clock size={13} />
                        </button>
                        <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 8px" }} onClick={() => setFieldHistoryPart(p)} title="Riwayat Perubahan">
                          <History size={13} />
                        </button>
                        <button className="btn-ghost inv-actions-wide" style={{ fontSize: 12.5, padding: "6px 10px" }} onClick={() => setAdjustingPart(p)}>
                          Sesuaikan Stok
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
              {visibleParts.length === 0 && (
                <tr><td colSpan={10} style={{ textAlign: "center", padding: 32, color: "var(--steel)" }}>
                  {lowStockOnly ? "Tidak ada part yang perlu diisi di kategori ini" : "Tidak ada part di kategori ini"}
                </td></tr>
              )}
            </tbody>
          </table>
        )}
      </div>

      {showForm && (
        <PartFormModal
          onClose={() => setShowForm(false)}
          onSaved={(p) => {
            // Upsert: a part whose fitment failed is reported once, then again after a retry.
            setParts((prev) => (prev.some((x) => x.id === p.id) ? prev.map((x) => (x.id === p.id ? p : x)) : [p, ...prev]));
            refreshSummary();
          }}
        />
      )}
      {editingPart && (
        <PartFormModal
          editingPart={editingPart}
          onClose={() => setEditingPart(null)}
          onSaved={(updated) => {
            setParts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
            refreshSummary();
          }}
        />
      )}
      {adjustingPart && (
        <StockAdjustmentModal
          part={adjustingPart}
          onClose={() => setAdjustingPart(null)}
          onAdjusted={(updated) => {
            setParts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
            refreshSummary();
          }}
        />
      )}
      {historyPart && (
        <MovementHistoryModal part={historyPart} onClose={() => setHistoryPart(null)} />
      )}
      {fieldHistoryPart && (
        <FieldChangeHistoryModal part={fieldHistoryPart} onClose={() => setFieldHistoryPart(null)} />
      )}
    </div>
  );
}

// ── Page shell: Spare Parts & Jasa (11 Dec 2026) ───────────────────
// One menu item, two tabs. The tab lives in the URL (?tab=jasa) so a link, a
// bookmark, Back/refresh and the old /dashboard/settings/service-items route
// all open the right one. Anything but "jasa" means the parts tab.

type InventoryTab = "parts" | "jasa";

const INVENTORY_TABS: { key: InventoryTab; label: string; href: string }[] = [
  { key: "parts", label: "Spare Parts & Fluids", href: "/dashboard/inventory" },
  { key: "jasa", label: "Jasa", href: "/dashboard/inventory?tab=jasa" },
];

function InventoryContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const tab: InventoryTab = searchParams.get("tab") === "jasa" ? "jasa" : "parts";
  const [counts, setCounts] = useState<Record<InventoryTab, number | null>>({ parts: null, jasa: null });

  // Both badges from the start, whichever tab opens first; the open tab then
  // keeps its own badge current through onCountChange. A failed count just
  // leaves its badge off — it never blocks the page.
  useEffect(() => {
    partsApi.stockSummary()
      .then((s) => setCounts((c) => ({ ...c, parts: s.total_parts })))
      .catch(() => undefined);
    serviceItemsApi.list()
      .then((r) => setCounts((c) => ({ ...c, jasa: r.results.filter((i) => i.is_active).length })))
      .catch(() => undefined);
  }, []);

  const selectTab = (next: InventoryTab) => {
    if (next === tab) return;
    const target = INVENTORY_TABS.find((t) => t.key === next);
    if (target) router.replace(target.href, { scroll: false });
  };

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <h1 className="display" style={{ fontSize: 30, marginBottom: 4, textTransform: "none" }}>Spare Parts & Jasa</h1>
        <p style={{ color: "var(--steel)", fontSize: 14 }}>Semua yang dijual bengkel: part dari gudang, jasa dari mekanik.</p>
      </div>

      <div role="tablist" aria-label="Spare Parts & Jasa"
        style={{ display: "flex", gap: 4, borderBottom: "1px solid var(--line)", marginBottom: 20, flexWrap: "wrap" }}>
        {INVENTORY_TABS.map((t) => {
          const active = t.key === tab;
          const count = counts[t.key];
          return (
            <button key={t.key} type="button" role="tab" id={`inventory-tab-${t.key}`}
              aria-selected={active} aria-controls="inventory-tabpanel"
              onClick={() => selectTab(t.key)}
              // 11 Dec 2026 — colours/hover/underline from .subnav-tab
              // (globals.css), driven by aria-selected; a 3px underline here.
              className="subnav-tab"
              style={{
                borderBottomWidth: 3, marginBottom: -1, padding: "10px 16px", fontSize: 15,
                display: "inline-flex", alignItems: "center", gap: 8,
              }}>
              {t.label}
              {count !== null && (
                <span className="mono" style={{
                  fontSize: 12, borderRadius: 99, padding: "1px 8px",
                  background: active ? "var(--rust-light)" : "var(--paper-2)",
                  color: active ? "var(--rust-dark)" : "var(--ink-soft)",
                }}>{count}</span>
              )}
            </button>
          );
        })}
      </div>

      <div role="tabpanel" id="inventory-tabpanel" aria-labelledby={`inventory-tab-${tab}`}>
        {tab === "jasa"
          ? <ServiceItemsPanel onCountChange={(n) => setCounts((c) => ({ ...c, jasa: n }))} />
          : <PartsTab onCountChange={(n) => setCounts((c) => ({ ...c, parts: n }))} />}
      </div>
    </div>
  );
}

// useSearchParams() needs a Suspense boundary under the static export, or
// the build fails — same requirement customer-detail/page.tsx documents.
export default function InventoryPage() {
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <InventoryContent />
    </Suspense>
  );
}
