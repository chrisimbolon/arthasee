"use client";
// =============================================================================
// === frontend/app/dashboard/estimate-detail/page.tsx ===
// Same query-param pattern as vehicle-detail/work-order-detail —
// static export needs every route's HTML identical regardless of
// ?id= value, since real estimate UUIDs don't exist at build time.
// =============================================================================
import { useActionItems } from "@/components/layout/ActionItemsContext";
import ReadinessBlockNotice from "@/components/readiness/ReadinessBlockNotice";
import Sheet, { SheetError, sheetErrorFrom, SheetErrorValue } from "@/components/ui/Sheet";
import { UnpaidJobsSheet } from "@/components/vehicles/UnpaidJobs";
import { unpaidJobsFromError, UnpaidJobsReport } from "@/lib/api/unpaidJobs";
import {
  Estimate, EstimateLineKind, EstimateRejectionReason, estimateLineItemsApi, estimatesApi,
} from "@/lib/api/estimates";
import { organizationsApi } from "@/lib/api/organizations";
import { partPriceFor } from "@/lib/api/priceGroups";
import JasaSearchInput, { priceLabel } from "@/components/service/JasaSearchInput";
import { Part, ServiceItem, partsApi, serviceItemsApi } from "@/lib/api/service";
import { ReadinessBlockedError, readinessBlockFromError } from "@/lib/readiness";
import { AlertTriangle, ArrowLeft, Download, Loader2, Plus, Printer, Trash2 } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";

// Shared handle for any small editable card on this page (KM Saat
// Masuk, Catatan dan Analisa) that has its own local "Simpan"
// button. Chris's own explicit ask, 1 Aug QA: SA shouldn't have to
// remember to click every small Simpan button before Setujui
// Estimasi — the page itself flushes any real unsaved edit right
// before approving. A genuine save failure (e.g. the odometer's own
// hard-block validation) throws, so the caller can abort the
// approval instead of silently discarding the value or approving past a real validation error.
interface FieldCardHandle {
  flush: () => Promise<void>;
}

const STATUS_LABEL: Record<string, string> = {
  PENDING: "Menunggu Persetujuan", APPROVED: "Disetujui", REJECTED: "Ditolak",
};
const STATUS_COLOR: Record<string, string> = {
  PENDING: "var(--rust)", APPROVED: "#2e7d4f", REJECTED: "var(--danger)",
};
const REASON_LABEL: Record<string, string> = {
  TOO_EXPENSIVE: "Harga Terlalu Mahal", WENT_ELSEWHERE: "Pilih Bengkel Lain",
  POSTPONED: "Ditunda Dulu", NOT_NEEDED: "Diputuskan Tidak Perlu", OTHER: "Lainnya",
};

function money(v: string | number) {
  return `Rp ${Number(v).toLocaleString("id-ID")}`;
}

// Made's own real, sketched structural input, 30 Jul follow-up
// meeting: a real quotation document reads as two clearly separate
// sections — Parts and Jasa (labor) — each with its own subtotal,
// both rolling into one final total. Deliberately NOT restructuring
// LineItemsSection's own flat, interactive editing list below to
// match this — that's the working, already-tested day-to-day
// editing interface, and this print document is a new, additional
// view built on top of the exact same underlying line_items, not a
// replacement for how they get edited.
function QuotationLineTable({ title, items }: { title: string; items: Estimate["line_items"] }) {
  const total = items.reduce((sum, li) => sum + Number(li.subtotal), 0);
  return (
    <div style={{ marginBottom: 22 }}>
      <h3 style={{ fontSize: 12.5, fontWeight: 700, marginBottom: 10, textTransform: "uppercase", color: "var(--steel)" }}>
        {title}
      </h3>
      <table className="data-table" style={{ width: "100%", marginBottom: 8 }}>
        <thead>
          <tr>
            <th>Deskripsi</th>
            <th style={{ textAlign: "right" }}>Jml</th>
            <th style={{ textAlign: "right" }}>Harga Satuan</th>
            <th style={{ textAlign: "right" }}>Subtotal</th>
          </tr>
        </thead>
        <tbody>
          {items.length === 0 ? (
            <tr><td colSpan={4} style={{ textAlign: "center", padding: 14, color: "var(--steel)" }}>Belum ada item.</td></tr>
          ) : items.map((li) => (
            <tr key={li.id}>
              <td>{li.description}</td>
              <td className="mono" style={{ textAlign: "right" }}>{li.quantity}</td>
              <td className="mono" style={{ textAlign: "right" }}>{money(li.unit_price)}</td>
              <td className="mono" style={{ textAlign: "right" }}>{money(li.subtotal)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div style={{ display: "flex", justifyContent: "flex-end", fontSize: 13.5 }}>
        <span style={{ color: "var(--steel)", marginRight: 10 }}>Total {title}</span>
        <span className="mono" style={{ fontWeight: 600 }}>{money(total)}</span>
      </div>
    </div>
  );
}

function PrintableQuotation({ estimate, orgName, orgAddress }: { estimate: Estimate; orgName: string | null; orgAddress: string | null }) {
  const partItems = estimate.line_items.filter((li) => li.kind === "part");
  const laborItems = estimate.line_items.filter((li) => li.kind === "labor");

  return (
    // 15 Dec 2026 — est-doc / est-grid-3: narrower padding and two columns on
    // a phone screen only (globals.css, "screen" media) — print is untouched.
    <div className="card est-doc" style={{ maxWidth: 720, margin: "0 auto 20px", padding: 40 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap", marginBottom: 28 }}>
        <div>
          <div className="display" style={{ fontSize: 22 }}>{orgName || "Arthasee"}</div>
          {orgAddress && (
            <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 2, maxWidth: 280, lineHeight: 1.4 }}>{orgAddress}</div>
          )}
          <div style={{ fontSize: 13, color: "var(--steel)", marginTop: 6 }}>QUOTATION / ESTIMASI</div>
        </div>
        <div style={{ textAlign: "right" }}>
          <div className="mono" style={{ fontSize: 15, fontWeight: 700 }}>EST #{estimate.number}</div>
          <div style={{ fontSize: 12.5, color: "var(--steel)", marginTop: 4 }}>
            {new Date(estimate.created_at).toLocaleDateString("id-ID", { day: "numeric", month: "long", year: "numeric" })}
          </div>
          <span style={{ display: "inline-block", marginTop: 8, fontSize: 11.5, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: STATUS_COLOR[estimate.status] }}>
            {STATUS_LABEL[estimate.status]}
          </span>
        </div>
      </div>

      <div className="est-grid-3" style={{ marginBottom: 24, paddingBottom: 20, borderBottom: "1px solid var(--line)" }}>
        <div>
          <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase" }}>Pelanggan</div>
          <div style={{ fontSize: 15, fontWeight: 600 }}>{estimate.customer_name}</div>
        </div>
        <div>
          <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase" }}>Nomor Plat</div>
          <div className="mono" style={{ fontSize: 15, fontWeight: 600 }}>{estimate.vehicle_plate}</div>
        </div>
        {/* 3 Sep 2026 — KM Saat Masuk added to the printed/PDF
            quotation, matching OdometerCard's own real field
            (estimate.odometer_km_intake) — the data already existed,
            captured at intake, it just never made it onto the actual
            document a customer sees. Nullable, same "—" fallback
            OdometerCard's own read-only view already uses. */}
        <div>
          <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase" }}>KM Saat Masuk</div>
          <div className="mono" style={{ fontSize: 15, fontWeight: 600 }}>
            {estimate.odometer_km_intake != null ? `${estimate.odometer_km_intake.toLocaleString("id-ID")} km` : "—"}
          </div>
        </div>
      </div>

      {estimate.diagnosis_notes && (
        <div style={{ marginBottom: 24 }}>
          <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>Catatan dan Analisa</div>
          {/* Bug caught in 1 Aug QA: a textarea holding two real
              lines ("Tenaga kurang" / "Asap tebal") was printing as
              one run-on sentence with no separator at all — the
              browser collapses \n by default unless told otherwise.
              whiteSpace: "pre-line" preserves real line breaks while
              still collapsing repeated spaces, same as any normal
              paragraph — the correct middle ground vs. "pre", which
              would also preserve accidental extra whitespace. */}
          <p style={{ fontSize: 13.5, whiteSpace: "pre-line" }}>{estimate.diagnosis_notes}</p>
        </div>
      )}

      <QuotationLineTable title="Parts" items={partItems} />
      <QuotationLineTable title="Jasa" items={laborItems} />

      {/* estimate.total, not partsTotal + laborTotal recomputed here
          — the API's own server-computed figure is the authoritative
          source, same discipline as invoice-detail trusting
          invoice.subtotal/balance_due directly rather than
          recalculating client-side. */}
      <div style={{ display: "flex", justifyContent: "flex-end", paddingTop: 14, borderTop: "1px solid var(--line)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", width: 260, fontSize: 17, fontWeight: 700 }}>
          <span>Total</span>
          <span className="mono">{money(estimate.total)}</span>
        </div>
      </div>

      {estimate.created_by_name && (
        <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 32, textAlign: "right" }}>
          Dibuat oleh {estimate.created_by_name}
        </p>
      )}
    </div>
  );
}

// Chris's own framing, 31 Jul: "estimasi is like a gate" — real
// odometer capture belongs here, before any diagnosis/quote work.
// Same editable-while-PENDING / read-only-otherwise pattern as
// DiagnosisCard, kept as its own separate component rather than
// merged into it — different concern, different validation rule.
const OdometerCard = forwardRef<FieldCardHandle, { estimate: Estimate; onUpdated: () => void }>(
  function OdometerCard({ estimate, onUpdated }, ref) {
  const editable = estimate.status === "PENDING";
  const [value, setValue] = useState(estimate.odometer_km_intake?.toString() ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isDirty = editable && value !== "" && value !== (estimate.odometer_km_intake?.toString() ?? "");

  const handleSave = async () => {
    if (!value) return;
    setSaving(true); setError(null);
    try {
      await estimatesApi.updateOdometer(estimate.id, Number(value));
      onUpdated();
    } catch (err) {
      // Backend hard-block returns a real, specific message — surface
      // it exactly, not a generic fallback, since the whole point is
      // telling SA precisely why it was rejected.
      const apiErrors = (err as { response?: { data?: { errors?: { odometer_km_intake?: string[] } } } })?.response?.data?.errors;
      setError(apiErrors?.odometer_km_intake?.[0] ?? "Gagal menyimpan KM saat masuk.");
      throw err; // re-thrown so a flush() called from Setujui Estimasi can abort the approval, not swallow a real validation failure
    } finally {
      setSaving(false);
    }
  };

  useImperativeHandle(ref, () => ({
    flush: async () => { if (isDirty) await handleSave(); },
  }));

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <div style={{ display: "flex", gap: 32, flexWrap: "wrap" }}>
        <div>
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>KM Terakhir Service</div>
          <div className="mono" style={{ fontSize: 16, fontWeight: 600 }}>
            {estimate.last_service_odometer_km != null ? `${estimate.last_service_odometer_km.toLocaleString("id-ID")} km` : "Belum ada riwayat"}
          </div>
        </div>
        <div>
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>KM Saat Masuk</div>
          {editable ? (
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <input className="input" type="number" min={0} style={{ width: 140 }} value={value} onChange={(e) => setValue(e.target.value)} />
              <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={handleSave} disabled={saving}>
                {saving ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
              </button>
            </div>
          ) : (
            <div className="mono" style={{ fontSize: 16, fontWeight: 600 }}>
              {estimate.odometer_km_intake != null ? `${estimate.odometer_km_intake.toLocaleString("id-ID")} km` : "—"}
            </div>
          )}
        </div>
      </div>
      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginTop: 12 }}>
          {error}
        </div>
      )}
    </div>
  );
});

const DiagnosisCard = forwardRef<FieldCardHandle, { estimate: Estimate; onUpdated: () => void }>(
  function DiagnosisCard({ estimate, onUpdated }, ref) {
  const editable = estimate.status === "PENDING";
  const [notes, setNotes] = useState(estimate.diagnosis_notes);
  const [saving, setSaving] = useState(false);

  const isDirty = editable && notes !== estimate.diagnosis_notes;

  const handleSave = async () => {
    setSaving(true);
    try {
      await estimatesApi.updateNotes(estimate.id, notes);
      onUpdated();
    } finally {
      setSaving(false);
    }
  };

  useImperativeHandle(ref, () => ({
    flush: async () => { if (isDirty) await handleSave(); },
  }));

  if (!editable) {
    return (
      <div className="card" style={{ marginBottom: 20 }}>
        <div style={{ fontSize: 14, color: "var(--ink)", fontWeight: 700, marginBottom: 8 }}>Catatan dan Analisa</div>
        {/* Same bug, same fix, as PrintableQuotation's own Catatan
            dan Analisa above — caught separately in 1 Aug QA because
            this is a genuinely different render path (the read-only
            view shown once an estimate is APPROVED/REJECTED, not the
            printed document), not a duplicate of the earlier fix.
            whiteSpace: "pre-line" preserves real line breaks
            ("Asap tebal" / "Rem kurang kuat") while still collapsing
            accidental repeated whitespace, same reasoning as before. */}
        <p style={{ fontSize: 14, whiteSpace: "pre-line" }}>{estimate.diagnosis_notes || "—"}</p>
      </div>
    );
  }

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <div style={{ fontSize: 14, color: "var(--ink)", fontWeight: 700, marginBottom: 8 }}>Catatan dan Analisa</div>
      <textarea className="input" rows={3} value={notes} onChange={(e) => setNotes(e.target.value)} style={{ marginBottom: 10 }} />
      <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={handleSave} disabled={saving}>
        {saving ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
      </button>
    </div>
  );
});

// 27 Dec 2026 — "Reguler Rp 250.000" under a line that costs something else.
// Nothing for a Reguler estimate, or when the shop hides the group.
function regularNote(estimate: Estimate, line: Estimate["line_items"][number]): string | null {
  if (estimate.price_group === null || estimate.price_group_name === null || line.regular_price === null) return null;
  return Number(line.unit_price) === Number(line.regular_price) ? "Harga Reguler" : `Reguler ${money(line.regular_price)}`;
}

// 27 Dec 2026 — Golongan Harga: which prices this estimate uses, and "Perbarui
// harga" when the customer's group changed after it was made. Never printed.
function PriceGroupCard({ estimate, onUpdated }: { estimate: Estimate; onUpdated: (e: Estimate) => void }) {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const change = estimate.price_change ?? null;
  // A shop without any groups sees "Reguler" everywhere: that says nothing.
  const showName = estimate.price_group_name !== null && (estimate.price_group !== null || change !== null);
  if (!showName && !change) return null;

  const refresh = async () => {
    setSaving(true); setError(null);
    try {
      onUpdated(await estimatesApi.refreshPrices(estimate.id));
    } catch (err) {
      const apiMessage = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setError(apiMessage || "Gagal memperbarui harga.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      {showName && <div style={{ fontSize: 14 }}>Golongan harga: <strong>{estimate.price_group_name}</strong></div>}
      {change && (
        <div role="status" style={{
          background: "var(--hazard-light)", color: "var(--ink)", borderRadius: 6, padding: "12px 14px", marginTop: showName ? 12 : 0,
          display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 12, fontSize: 13.5, lineHeight: 1.5,
        }}>
          <span style={{ flex: "1 1 260px" }}>
            <strong>
              {change.from && change.to
                ? `Golongan ${estimate.customer_name} berubah dari ${change.from} ke ${change.to}.`
                : `Harga untuk ${estimate.customer_name} berubah.`}
            </strong>{" "}
            Total menjadi <span className="mono">{money(change.total)}</span>. Harga yang diketik sendiri tidak ikut berubah.
          </span>
          <button className="btn-rust" onClick={refresh} disabled={saving}>
            {saving && <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />} Perbarui harga
          </button>
        </div>
      )}
      {error && <div role="alert" style={{ color: "var(--danger)", fontSize: 13, marginTop: 8 }}>{error}</div>}
    </div>
  );
}

function LineItemsSection({ estimate, catalog, serviceItems, vehicleClass, onUpdated }: {
  estimate: Estimate; catalog: Part[]; serviceItems: ServiceItem[]; vehicleClass: string; onUpdated: () => void;
}) {
  const editable = estimate.status === "PENDING";
  const [kind, setKind] = useState<EstimateLineKind>("labor");
  const [description, setDescription] = useState("");
  // 21 Oct 2026 (Phase 21, Task 21.4) — the Daftar Jasa item picked in the
  // jasa search box, if any. Cleared as soon as the text no longer matches
  // its name (then it's a free-text jasa again). The price it pre-fills
  // stays editable (Chris, 21 Oct: don't lock).
  const [serviceItem, setServiceItem] = useState<ServiceItem | null>(null);
  const [partId, setPartId] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [unitPrice, setUnitPrice] = useState("");
  const [priceFocused, setPriceFocused] = useState(false);
  // 24 Sep 2026 — Made's own stated policy: a workshop must earn margin on
  // parts, HPP alone is not enough. The selected part's own cost_price,
  // tracked alongside unitPrice so the warning below can compare live as
  // the person types, without re-looking the part up on every keystroke.
  const [selectedCostPrice, setSelectedCostPrice] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [lineError, setLineError] = useState<string | null>(null);

  // Real gap caught in QA: selecting a Part previously only set
  // partId — nothing ever read that part's own current price from
  // the inventory catalog, so SA had to know and manually type it
  // every time, completely disconnected from real inventory data.
  // The field stays editable after auto-fill, not disabled — a
  // genuine quoted price occasionally needs to differ from the
  // current catalog price, same "real default, still overridable"
  // pattern already used for RecordRealizationModal's own amount
  // pre-fill.
  //
  // unitPrice itself always stays clean raw digits ("120000"), never
  // a formatted display string — Part.unit_price can come back from
  // the backend as "120000.00" (a real Decimal serialization, not a
  // display value), so this rounds it to a plain integer string,
  // matching the same "money() never shows Rupiah cents" convention
  // already used everywhere else in this app.
  const handlePartChange = (id: string) => {
    setPartId(id);
    const selected = catalog.find((p) => p.id === id);
    // 27 Dec 2026 — in the estimate's own price group (Golongan Harga).
    setUnitPrice(selected ? String(Math.round(Number(partPriceFor(selected, estimate.price_group)))) : "");
    // cost_price is 0 for a part with no real GRN yet (§ formatDateShortID's
    // own sibling convention elsewhere: 0/unset means "unknown", not "free") —
    // null in that case, same as marginPercent() on the inventory page, so the
    // warning below never fires against a fake zero cost.
    const cost = selected ? Number(selected.cost_price) : 0;
    setSelectedCostPrice(selected && cost > 0 ? cost : null);
  };

  // Also clears a stale auto-filled price when switching away from
  // Part — otherwise a Jasa entry could silently inherit whatever
  // unrelated part's price was showing a moment ago.
  const handleKindChange = (newKind: EstimateLineKind) => {
    setKind(newKind);
    setPartId(""); setDescription(""); setUnitPrice(""); setSelectedCostPrice(null); setServiceItem(null);
  };

  const handleJasaTyped = (text: string) => {
    setDescription(text);
    if (serviceItem && text !== serviceItem.name) setServiceItem(null);
  };

  const handleJasaPicked = (item: ServiceItem) => {
    setDescription(item.name);
    setServiceItem(item);
    setUnitPrice(String(Math.round(Number(item.price_for_vehicle ?? item.default_price))));
  };

  const addLine = async () => {
    if (kind === "labor" && (!description || !unitPrice)) return;
    if (kind === "part" && (!partId || !unitPrice)) return;
    setSaving(true); setLineError(null);
    try {
      await estimateLineItemsApi.create(estimate.id, {
        kind, description: kind === "part" ? (catalog.find((p) => p.id === partId)?.name ?? description) : description,
        quantity: Number(quantity) || 1, unit_price: Number(unitPrice), part: kind === "part" ? partId : undefined,
        service_item: kind === "labor" && serviceItem ? serviceItem.id : undefined,
      });
      setDescription(""); setPartId(""); setQuantity("1"); setUnitPrice(""); setServiceItem(null);
      onUpdated();
    } catch (err) {
      // 27 Dec 2026 — e.g. staff typing less than this customer's price.
      const apiMessage = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setLineError(apiMessage || "Gagal menambah item.");
    } finally {
      setSaving(false);
    }
  };

  const removeLine = async (id: string) => {
    await estimateLineItemsApi.remove(id);
    onUpdated();
  };

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <h3 style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>Item Estimasi</h3>
      {estimate.line_items.length === 0 && <p style={{ color: "var(--steel)", fontSize: 13.5, marginBottom: 12 }}>Belum ada item.</p>}
      <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: editable ? 16 : 0 }}>
        {estimate.line_items.map((li) => (
          <div key={li.id} className="mono" style={{ fontSize: 13, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span>
              {li.description} × {li.quantity}
              {regularNote(estimate, li) && (
                <span style={{ display: "block", fontFamily: "inherit", fontSize: 11.5, color: "var(--steel)" }}>{regularNote(estimate, li)}</span>
              )}
            </span>
            <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {money(li.subtotal)}
              {editable && (
                <button onClick={() => removeLine(li.id)} style={{ background: "none", border: "none", display: "flex", color: "var(--steel)" }}>
                  <Trash2 size={14} />
                </button>
              )}
            </span>
          </div>
        ))}
      </div>

      {editable && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select className="input" style={{ width: 90 }} value={kind} onChange={(e) => handleKindChange(e.target.value as EstimateLineKind)}>
            <option value="labor">Jasa</option>
            <option value="part">Part</option>
          </select>
          {kind === "part" ? (
            <select className="input" style={{ flex: 1, minWidth: 160 }} value={partId} onChange={(e) => handlePartChange(e.target.value)}>
              <option value="">— Pilih Part —</option>
              {catalog.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.current_stock} {p.unit})</option>)}
            </select>
          ) : (
            <JasaSearchInput
              style={{ flex: 1, minWidth: 160 }} placeholder="Ketik jasa, mis. Ganti Oli"
              value={description} onChange={handleJasaTyped} onPick={handleJasaPicked}
              items={serviceItems} showPrices vehicleClass={vehicleClass}
            />
          )}
          <input className="input" style={{ width: 60 }} type="number" min={1} value={quantity} onChange={(e) => setQuantity(e.target.value)} />
          <input
            className="input" style={{ width: 120 }} type="text" inputMode="numeric" placeholder="Harga"
            // Real, controllable formatting only — deliberately not
            // type="number", whose display formatting is the
            // browser's own OS-level locale behavior, outside the
            // app's control (the exact odd "120000,00" rendering
            // caught in QA). Shows plain raw digits while actively
            // typing (avoids cursor-jump bugs that come with
            // reformatting on every keystroke), then reformats with
            // real thousands separators on blur — id-ID locale,
            // period separator, no decimals, matching money()'s own
            // convention used everywhere else in this app.
            value={priceFocused || !unitPrice ? unitPrice : Number(unitPrice).toLocaleString("id-ID")}
            onFocus={() => setPriceFocused(true)}
            onBlur={() => setPriceFocused(false)}
            onChange={(e) => setUnitPrice(e.target.value.replace(/[^0-9]/g, ""))}
          />
          <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={addLine} disabled={saving}>
            <Plus size={13} /> Tambah
          </button>
        </div>
      )}

      {lineError && (
        <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginTop: 10 }}>{lineError}</div>
      )}

      {/* 24 Sep 2026 — warning only, never a block. Made's own stated rule
          ("harus ada margin dari HPP") is a business judgment call, not an
          accounting-integrity guardrail — a warranty replacement or a
          deliberate goodwill price is a real, legitimate reason to override
          this, and only the person entering the line can make that call. */}
      {/* 21 Oct 2026 (Phase 21, Task 21.4) — where the pre-filled jasa price came from. */}
      {editable && kind === "labor" && serviceItem && (
        <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 6 }}>
          Dari Daftar Jasa: {priceLabel(serviceItem, vehicleClass)} — harga boleh diubah.
        </div>
      )}

      {editable && kind === "part" && selectedCostPrice !== null && unitPrice !== "" && Number(unitPrice) <= selectedCostPrice && (
        <div style={{ fontSize: 12, color: "var(--danger)", marginTop: 6 }}>
          Harga di bawah atau sama dengan HPP ({money(String(selectedCostPrice))}) — bengkel tidak akan untung dari part ini.
        </div>
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14, paddingTop: 14, borderTop: "1px solid var(--line)" }}>
        <span style={{ fontSize: 15, fontWeight: 700 }}>Total: <span className="mono">{money(estimate.total)}</span></span>
      </div>
      {/* 27 Dec 2026 — only sent to the owner. */}
      {estimate.parts_profit && (
        <div style={{ textAlign: "right", fontSize: 12.5, color: "var(--steel)", marginTop: 6 }}>
          Untung part dan oli:{" "}
          <strong className="mono" style={{ color: Number(estimate.parts_profit.amount) < 0 ? "var(--danger)" : "var(--ink)" }}>
            {money(estimate.parts_profit.amount)}
          </strong>{" "}
          {estimate.parts_profit.without_cost > 0 && `, belum termasuk ${estimate.parts_profit.without_cost} part tanpa HPP `}
          (hanya terlihat oleh pemilik)
        </div>
      )}
    </div>
  );
}

function EstimateDetailContent() {
  const searchParams = useSearchParams();
  const estimateId = searchParams.get("id") ?? "";
  // 15 Dec 2026 — approving / rejecting here updates the "Perlu tindakan"
  // count in the menu at once, not on the next page change.
  const { refresh: refreshActionItems } = useActionItems();
  const [estimate, setEstimate] = useState<Estimate | null>(null);
  const [catalog, setCatalog] = useState<Part[]>([]);
  const [orgName, setOrgName] = useState<string | null>(null);
  const [orgAddress, setOrgAddress] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 20 Sep 2026 — the readiness gate's own 409 on approval, with its real reasons.
  const [blocked, setBlocked] = useState<ReadinessBlockedError | null>(null);
  const [rejectReason, setRejectReason] = useState<EstimateRejectionReason>("TOO_EXPENSIVE");
  const [rejectNotes, setRejectNotes] = useState("");
  const [rejecting, setRejecting] = useState(false);
  // 26 Dec 2026 (#74) — Setujui asks once more: it creates the Work Order and
  // takes the parts out of stock, and can't be undone.
  const [confirmApprove, setConfirmApprove] = useState(false);
  const [approveError, setApproveError] = useState<SheetErrorValue | null>(null);
  const [unpaid, setUnpaid] = useState<UnpaidJobsReport | null>(null);
  const odometerRef = useRef<FieldCardHandle>(null);
  const diagnosisRef = useRef<FieldCardHandle>(null);

  const load = () => estimatesApi.get(estimateId).then(setEstimate).finally(() => setLoading(false));
  useEffect(() => { if (estimateId) load(); }, [estimateId]);
  useEffect(() => { partsApi.list().then(setCatalog); }, []);
  // 21 Oct 2026 (Phase 21, Task 21.4) — Daftar Jasa, priced for THIS vehicle.
  // A failure just leaves the jasa box as plain free text, as before.
  const [serviceItems, setServiceItems] = useState<ServiceItem[]>([]);
  const [vehicleClass, setVehicleClass] = useState("");
  const vehicleId = estimate?.vehicle;
  const priceGroup = estimate?.price_group;
  useEffect(() => {
    if (!vehicleId) return;
    serviceItemsApi.list({ vehicleId, priceGroup })
      .then((res) => { setServiceItems(res.results); setVehicleClass(res.vehicle_class ?? ""); })
      .catch(() => setServiceItems([]));
  }, [vehicleId, priceGroup]);
  useEffect(() => {
    organizationsApi.mine().then((res) => {
      if (res) { setOrgName(res.organization.name); setOrgAddress(res.organization.address); }
    });
  }, []);

  // Saves what is still typed, then opens the confirm sheet.
  const askApprove = async () => {
    // Chris's own explicit ask, 1 Aug QA: three separate small
    // "Simpan" buttons on this page (KM Saat Masuk, Catatan dan
    // Analisa) made it too easy to lose a real typed value if
    // Setujui Estimasi got clicked first, before either. Flush both
    // right here rather than trusting SA to remember every button —
    // a no-op if nothing's actually unsaved, and a genuine failure
    // (e.g. the odometer's own hard-block) aborts the approval
    // outright instead of silently discarding the value.
    if (busy) return;
    setBusy(true); setError(null); setBlocked(null);
    try {
      await odometerRef.current?.flush();
      await diagnosisRef.current?.flush();
    } catch {
      setError("Ada perubahan (KM atau catatan) yang gagal disimpan — perbaiki dulu sebelum menyetujui.");
      return;
    } finally {
      setBusy(false);
    }
    setApproveError(null);
    setConfirmApprove(true);
  };

  const approve = async (unpaidReason?: string) => {
    await estimatesApi.approve(estimateId, unpaidReason);
    setConfirmApprove(false);
    setUnpaid(null);
    load();
    void refreshActionItems(true);
  };

  const handleApprove = async () => {
    if (busy) return;
    setBusy(true); setApproveError(null); setBlocked(null);
    try {
      await approve();
    } catch (err) {
      const report = unpaidJobsFromError(err);
      if (report) { setConfirmApprove(false); setUnpaid(report); return; }
      // 20 Sep 2026 — approval is a readiness-gated action (creating an estimate is
      // deliberately not). The gate's `message` is only a generic summary sentence;
      // the specific reasons live in `blocks`, so show those — in the sheet, and
      // on the page behind it, where the notice also has its "fix this" buttons.
      setApproveError(sheetErrorFrom(err, "Estimasi belum dapat disetujui."));
      setBlocked(readinessBlockFromError(err, "Estimasi belum dapat disetujui."));
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    setBusy(true); setError(null);
    try {
      await estimatesApi.reject(estimateId, rejectReason, rejectNotes);
      setRejecting(false);
      load();
      void refreshActionItems(true);
    } catch {
      setError("Gagal menolak estimasi.");
    } finally {
      setBusy(false);
    }
  };

  // Made's own urgent ask, 30 Jul follow-up: SA/cashier need a real
  // PDF file so they can forward it themselves via their own
  // WhatsApp — deliberately not automated sending, just a download.
  // Not a plain <a href> — this API needs a bearer token in a
  // header a normal link click can't attach, same reasoning already
  // proven for the termin report's own export button.
  const handleDownloadPdf = async () => {
    setDownloadingPdf(true); setError(null);
    try {
      const blob = await estimatesApi.downloadQuotationPdf(estimateId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `Estimasi_${estimate?.number ?? estimateId}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("Gagal mengunduh PDF.");
    } finally {
      setDownloadingPdf(false);
    }
  };

  // Made's own urgent request: a real, downloadable PDF so SA/cashier
  // can forward the quotation themselves via their own WhatsApp —
  // deliberately not the automated WhatsApp integration, which is
  // still on hold and unscoped separately. Same blob-download pattern
  // already proven for the contracts termin export: fetch through
  // the authenticated axios instance, trigger the browser download
  // manually — a plain <a href> link would silently 401 instead,
  // since this API needs a bearer token in a header a normal link
  // click has no way to attach.
  if (!estimateId) {
    return <div style={{ color: "var(--danger)" }}>Estimasi tidak ditemukan — tidak ada ID yang diberikan.</div>;
  }
  if (loading || !estimate) {
    return <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>;
  }

  // Same "has anything real been added yet" check already used for
  // the Rp 0 warning in the approve sheet — a real Parts or Jasa line
  // is what makes this an actual document worth sending, not just
  // an empty PENDING estimate carrying a header and Rp 0 everywhere.
  const hasContent = Number(estimate.total) > 0;

  return (
    <div>
      {/* Print stylesheet — identical pattern to invoice-detail's own,
          reused deliberately rather than reinvented: hides everything
          outside the document itself (sidebar, back link, editing
          tools, status controls) when actually printed/exported to
          PDF via the browser. */}
      <style>{`
        @media print {
          .no-print { display: none !important; }
          aside { display: none !important; }
          body, main { margin: 0 !important; padding: 0 !important; }
        }
      `}</style>

      <div className="no-print wod-top">
        <Link href={`/dashboard/vehicle-detail?id=${estimate.vehicle}`} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13.5, color: "var(--steel)" }}>
          <ArrowLeft size={14} /> Kembali ke Kendaraan
        </Link>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {/* Chris's own explicit call, 1 Aug QA: a Rp 0 estimate
              with no real Parts/Jasa lines has nothing to actually
              communicate — downloading/printing it produces a blank
              shell, and it's too easy for SA to click either button
              on a fresh estimate before adding anything. Disabled
              (not hidden) with a tooltip, so the button's presence
              still signals the feature exists, just not yet
              usable — same choice already made for other guarded
              actions in this app (frozen-after-invoice, etc). */}
          <button
            className="btn-ghost"
            onClick={handleDownloadPdf}
            disabled={downloadingPdf || !hasContent}
            title={!hasContent ? "Tambah item Parts/Jasa terlebih dahulu" : undefined}
          >
            {downloadingPdf ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Download size={15} />}
            <span><span className="wod-hide-narrow">Download </span>PDF</span>
          </button>
          <button
            className="btn-rust"
            onClick={() => window.print()}
            disabled={!hasContent}
            title={!hasContent ? "Tambah item Parts/Jasa terlebih dahulu" : undefined}
          >
            <Printer size={15} /> Cetak
          </button>
        </div>
      </div>

      {blocked && <ReadinessBlockNotice blocked={blocked} />}
      {error && <div className="no-print" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 16 }}>{error}</div>}

        <PrintableQuotation estimate={estimate} orgName={orgName} orgAddress={orgAddress} />

      <div className="no-print">
        <OdometerCard ref={odometerRef} estimate={estimate} onUpdated={load} />
        <DiagnosisCard ref={diagnosisRef} estimate={estimate} onUpdated={load} />
        <PriceGroupCard estimate={estimate} onUpdated={setEstimate} />
        {/* key: after "Perbarui harga" a half-typed item starts again at the new prices. */}
        <LineItemsSection key={estimate.price_group ?? "reguler"} estimate={estimate} catalog={catalog} serviceItems={serviceItems} vehicleClass={vehicleClass} onUpdated={load} />

        {estimate.status === "APPROVED" && estimate.work_order && (
          <div className="card" style={{ textAlign: "center", padding: 24 }}>
            <p style={{ fontSize: 14, marginBottom: 10 }}>Estimasi disetujui — work order telah dibuat.</p>
            <Link href={`/dashboard/work-order-detail?id=${estimate.work_order}`} className="btn-rust" style={{ display: "inline-flex" }}>
              Lihat Work Order
            </Link>
          </div>
        )}

        {estimate.status === "REJECTED" && (
          <div className="card" style={{ padding: 20 }}>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>Alasan Penolakan</div>
            <p style={{ fontSize: 14, marginBottom: estimate.rejection_notes ? 6 : 0 }}>{REASON_LABEL[estimate.rejection_reason] ?? estimate.rejection_reason}</p>
            {estimate.rejection_notes && <p style={{ fontSize: 13, color: "var(--steel)" }}>{estimate.rejection_notes}</p>}
          </div>
        )}

        {/* 15 Dec 2026 — on phones this bar stays at the bottom of the screen
            (.wod-actions, same as the Work Order page). */}
        {estimate.status === "PENDING" && !rejecting && (
          <div className="wod-actions">
            <div className="wod-actions-row">
              <button className="btn-ghost" disabled={busy} onClick={() => setRejecting(true)}>Tolak</button>
              <button className="btn-rust wod-actions-main" disabled={busy} onClick={askApprove}>Setujui Estimasi</button>
            </div>
          </div>
        )}

        {estimate.status === "PENDING" && rejecting && (
          <div className="card" style={{ padding: 20 }}>
            <div style={{ marginBottom: 12 }}>
              <label className="label">Alasan Penolakan</label>
              <select className="input" value={rejectReason} onChange={(e) => setRejectReason(e.target.value as EstimateRejectionReason)}>
                {Object.entries(REASON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </div>
            <div style={{ marginBottom: 16 }}>
              <label className="label">Catatan <span style={{ textTransform: "none", fontWeight: 400 }}>(opsional)</span></label>
              <input className="input" value={rejectNotes} onChange={(e) => setRejectNotes(e.target.value)} />
            </div>
            <div style={{ display: "flex", gap: 10 }}>
              <button className="btn-rust" disabled={busy} onClick={handleReject}>Konfirmasi Penolakan</button>
              <button className="btn-ghost" disabled={busy} onClick={() => setRejecting(false)}>Batal</button>
            </div>
          </div>
        )}

        {unpaid && <UnpaidJobsSheet report={unpaid} action="setujui" onAllow={approve} onClose={() => setUnpaid(null)} />}

        {confirmApprove && (
          <Sheet
            busy={busy} onClose={() => setConfirmApprove(false)}
            title={<>Setujui estimasi <span className="mono">#{estimate.number}</span>?</>}
          >
            <dl className="sheet-facts">
              <div><dt>Kendaraan</dt><dd className="mono">{estimate.vehicle_plate}</dd></div>
              <div><dt>Pelanggan</dt><dd>{estimate.customer_name || "—"}</dd></div>
              <div><dt>Total</dt><dd className="mono" style={{ fontWeight: 600 }}>{money(estimate.total)}</dd></div>
            </dl>
            <p className="sheet-note">Estimasi menjadi Work Order, dan part di dalamnya langsung keluar dari stok.</p>
            {!hasContent && (
              <p className="sheet-warn"><AlertTriangle size={15} aria-hidden="true" /> Estimasi ini belum punya item (Rp 0).</p>
            )}
            <SheetError error={approveError} />
            <div className="sheet-actions">
              <button type="button" className="btn-rust sheet-btn" onClick={handleApprove} disabled={busy}>
                {busy && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
                Ya, setujui
              </button>
            </div>
            <button type="button" className="sheet-cancel" onClick={() => setConfirmApprove(false)} disabled={busy}>Batal</button>
          </Sheet>
        )}
      </div>
    </div>
  );
}

export default function EstimateDetailPage() {
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <EstimateDetailContent />
    </Suspense>
  );
}
