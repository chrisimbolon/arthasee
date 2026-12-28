"use client";
// =============================================================================
// === frontend/app/dashboard/vehicle-detail/page.tsx ===
// Was app/dashboard/vehicles/[id]/page.tsx — moved from a dynamic
// path segment to a query param specifically to support static
// export. A dynamic route needs every possible URL known at build
// time; real vehicle UUIDs only exist after a shop creates them, so
// that's structurally impossible here. A query string doesn't have
// that problem — the served HTML is identical regardless of ?id=
// value, and the client-side JS reads it once loaded.
//
// RESTRUCTURED — confirmed with Made across several rounds of
// follow-up calls:
//   - "Catat Servis Baru" (the old free-text quick-entry form) is
//     removed entirely. It used to exist as a competing pathway
//     alongside "Buat Work Order", with nothing distinguishing when
//     to use which — a real UX gap Sansan's review flagged directly.
//     Work Order now genuinely covers everything that button used
//     to (including backdating, via the optional service_date on
//     close — see work-order-detail/page.tsx).
//   - Riwayat Servis is now strictly read-only. "+ Gunakan Part dari
//     Katalog" is gone from every entry, including pre-Work-Order
//     legacy records — parts are only ever logged through an active
//     Work Order now, never retroactively against a closed record.
//   - The Work Order section defaults to active-only
//     (OPEN/IN_PROGRESS/QC).
//
// SECOND ROUND — Sansan's remaining point, now resolved: a completed
// WorkOrder used to still render as its own separate card behind a
// history toggle in the Work Order section, disconnected from the
// ServiceRecord it produced sitting in Riwayat Servis below — "two
// disconnected sections" for one real job, exactly what he flagged.
// Per PROJECT_STATE, WorkOrder and ServiceRecord stay two genuinely
// separate models (deliberate, confirmed with Made) — so the fix is
// a read-only link, not a data-model merge:
//   - DONE WorkOrders are no longer shown in WorkOrdersSection at
//     all — a done order's real, final form is the ServiceRecord it
//     promoted into, which already has its own card below.
//   - Every Riwayat Servis card now shows a small "WO #N" link
//     (ServiceRecord.work_order_number) back to the WorkOrder that
//     produced it, when one exists — one entry, one link, not two
//     unrelated cards.
//   - WorkOrdersSection's history toggle is now CANCELLED-only.
//     Cancelled orders genuinely have nowhere else to live —
//     WorkOrder.cancel() never creates a ServiceRecord, only
//     close() does — so they'd vanish from view entirely if treated
//     the same as DONE. They stay real, visible history, just in
//     their own small section rather than implying they became a
//     real visit.
//
// THIRD ROUND, 6 Aug — D1, Made's own explicit ask: an incoming
// letter linked to a vehicle should surface directly in that
// vehicle's own history, not just live in a separate mailroom page a
// real click away. LinkedLettersSection below is deliberately
// read-only — adding a letter still happens on the main Letters
// page (/dashboard/letters), which already owns the full upload
// form with customer/vehicle pickers; duplicating that whole modal
// here would be real, avoidable maintenance surface for a feature
// this page doesn't need to own.
// =============================================================================
import VehiclePhotoGallery from "@/components/photos/VehiclePhotoGallery";
import { sheetErrorFrom } from "@/components/ui/Sheet";
import { UnpaidJobsNotice, UnpaidJobsSheet, useUnpaidJobs } from "@/components/vehicles/UnpaidJobs";
import { EstimateStatus, EstimateSummary, estimatesApi } from "@/lib/api/estimates";
import { newJobGate, unpaidJobsFromError, UnpaidJobsReport } from "@/lib/api/unpaidJobs";
import { LaborLinePayload, invoicesApi } from "@/lib/api/invoicing";
import { IncomingLetter, lettersApi } from "@/lib/api/letters";
import { ServiceRecord, VEHICLE_CLASSES, Vehicle, VehicleFieldChange, isVehicleClass, vehiclesApi } from "@/lib/api/service";
import { WorkOrderStatus, WorkOrderSummary, workOrdersApi } from "@/lib/api/workorders";
import { formatDateID } from "@/lib/format";
import BrandModelSelect from "@/components/customers/BrandModelSelect";
import { guessBrandModel } from "@/lib/customerDirectory";
import { useVehicleCatalog } from "@/lib/useVehicleCatalog";
import { VehicleDraft, VehicleDraftField, vehicleEditErrors, vehicleEditPayload, vehicleEditProblems, vehicleToDraft } from "@/lib/vehicleForm";
import { AlertTriangle, ArrowLeft, Calendar, ChevronDown, ChevronRight, ClipboardList, FileSearch, FileText, Inbox, Loader2, Pencil, Plus, Receipt, Trash2, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

interface LaborLine {
  key:         string;
  description: string;
  quantity:    string;
  unit_price:  string;
  // 19 Oct 2026 (Phase 21, Task 21.2) -- where a pre-filled line came from.
  source?:     "estimate" | "work_order" | "price_list";
  // 21 Oct 2026 (Task 21.4) -- shown under a "price_list" line.
  priceNote?:  string;
}

function PartUsageDisplay({ record }: { record: ServiceRecord }) {
  if (record.part_usages.length === 0) return null;
  return (
    <div style={{ marginTop: record.parts_replaced ? 8 : 0, display: "flex", flexDirection: "column", gap: 4, marginBottom: 8 }}>
      {record.part_usages.map((pu) => (
        <div key={pu.id} className="mono" style={{ fontSize: 12.5, color: "var(--steel)", display: "flex", justifyContent: "space-between" }}>
          <span>{pu.part_name} × {pu.quantity} {pu.unit}</span>
          <span>@ Rp {Number(pu.unit_price_at_time).toLocaleString("id-ID")}</span>
        </div>
      ))}
    </div>
  );
}

function CreateInvoiceModal({ record, onClose, onCreated }: {
  record: ServiceRecord; onClose: () => void; onCreated: (invoiceId: string) => void;
}) {
  const [laborLines, setLaborLines] = useState<LaborLine[]>([
    { key: crypto.randomUUID(), description: "", quantity: "1", unit_price: "" },
  ]);
  const [saving, setSaving] = useState(false);
  const [error, setError]   = useState<string | null>(null);
  const [loadingSuggestions, setLoadingSuggestions] = useState(true);

  // 19 Oct 2026 (Phase 21, Task 21.2) -- since 21.1 the WO carries no
  // price, so the jasa lines are pre-filled from the server: priced from
  // the approved estimate where one exists (Chris/Made, 16 Oct), blank for
  // jasa added on the WO. Everything stays editable; nothing is saved
  // until "Buat Invoice". If the call fails, the form simply starts empty
  // as before.
  useEffect(() => {
    let cancelled = false;
    invoicesApi.suggestedLaborLines(record.id)
      .then((lines) => {
        if (cancelled || lines.length === 0) return;
        setLaborLines(lines.map((l) => ({
          key: crypto.randomUUID(),
          description: l.description,
          quantity: String(Number(l.quantity) || 1),
          unit_price: l.unit_price === null ? "" : String(Math.round(Number(l.unit_price))),
          source: l.source,
          priceNote: l.source === "price_list"
            ? (l.price_source === "class" && l.vehicle_class
                ? `Harga ${l.vehicle_class} dari Daftar Jasa`
                : "Harga default dari Daftar Jasa (Jenis Bodi belum diisi)")
            : undefined,
        })));
      })
      .catch(() => { /* keep the empty starting row */ })
      .finally(() => { if (!cancelled) setLoadingSuggestions(false); });
    return () => { cancelled = true; };
  }, [record.id]);

  const addLine = () => setLaborLines((prev) => [...prev, { key: crypto.randomUUID(), description: "", quantity: "1", unit_price: "" }]);
  const removeLine = (key: string) => setLaborLines((prev) => prev.filter((l) => l.key !== key));
  const updateLine = (key: string, field: keyof Omit<LaborLine, "key">, value: string) =>
    setLaborLines((prev) => prev.map((l) => (l.key === key ? { ...l, [field]: value } : l)));

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    // 19 Oct 2026 (Phase 21, Task 21.2) -- a jasa line with a name but no
    // price used to be dropped silently. Now that lines arrive pre-filled
    // from the WO, that would quietly leave real work off the bill.
    const unpriced = laborLines.filter((l) => l.description.trim() && l.unit_price === "");
    if (unpriced.length > 0) {
      setError(`Isi harga untuk: ${unpriced.map((l) => l.description).join(", ")} — atau hapus barisnya (isi 0 jika gratis).`);
      return;
    }
    setSaving(true); setError(null);
    const payload: LaborLinePayload[] = laborLines
      .filter((l) => l.description && l.unit_price)
      .map((l) => ({ description: l.description, quantity: Number(l.quantity) || 1, unit_price: Number(l.unit_price) }));
    try {
      const invoice = await invoicesApi.create(record.id, payload);
      onCreated(invoice.id);
    } catch (err) {
      const apiMessage = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setError(apiMessage || "Gagal membuat invoice.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100, overflowY: "auto", padding: "40px 0" }}>
      <div className="card" style={{ width: 560, background: "var(--paper-3)" }}>
        <h2 style={{ fontSize: 18, fontWeight: 700, marginBottom: 4 }}>Buat Invoice</h2>
        <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 16 }}>
          {formatDateID(record.service_date)} — {record.issue_description.split("\n").filter((line) => line.trim() !== "").join(", ")}
        </p>

        {record.original_estimate_total && (
          <div style={{ background: "var(--paper)", border: "1px solid var(--line)", borderRadius: 6, padding: "8px 12px", marginBottom: 16, fontSize: 13 }}>
            Awalnya diestimasi: <span className="mono" style={{ fontWeight: 600 }}>Rp {Number(record.original_estimate_total).toLocaleString("id-ID")}</span>
            <span style={{ color: "var(--steel)" }}> — hanya referensi, pekerjaan bisa berubah selama perbaikan.</span>
          </div>
        )}

        {record.part_usages.length > 0 && (
          <div style={{ marginBottom: 16 }}>
            <div className="label" style={{ marginBottom: 6 }}>Part (dari catatan servis)</div>
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {record.part_usages.map((pu) => (
                <div key={pu.id} className="mono" style={{ fontSize: 13, display: "flex", justifyContent: "space-between", color: "var(--ink-soft)" }}>
                  <span>{pu.part_name} × {pu.quantity} {pu.unit}</span>
                  <span>Rp {(Number(pu.unit_price_at_time) * Number(pu.quantity)).toLocaleString("id-ID")}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}

        <form onSubmit={handleSubmit}>
          <div className="label" style={{ marginBottom: 6 }}>Jasa</div>
          {loadingSuggestions && (
            <p style={{ fontSize: 12.5, color: "var(--steel)", marginBottom: 8 }}>Memuat jasa dari work order…</p>
          )}
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: 10 }}>
            {laborLines.map((line) => (
              <div key={line.key}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <input className="input" style={{ flex: 2 }} placeholder="Jasa Servis Rem" value={line.description} onChange={(e) => updateLine(line.key, "description", e.target.value)} />
                <input className="input" style={{ width: 60 }} type="number" min={1} value={line.quantity} onChange={(e) => updateLine(line.key, "quantity", e.target.value)} />
                <input className="input" style={{ flex: 1 }} type="number" min={0} placeholder="Harga" value={line.unit_price} onChange={(e) => updateLine(line.key, "unit_price", e.target.value)} />
                <button type="button" onClick={() => removeLine(line.key)} style={{ background: "none", border: "none", display: "flex", color: "var(--steel)" }}>
                  <Trash2 size={15} />
                </button>
              </div>
              {line.source === "estimate" && (
                <div style={{ fontSize: 11.5, color: "var(--steel)", marginTop: 3 }}>Harga dari estimasi yang disetujui pelanggan</div>
              )}
              {line.source === "price_list" && line.priceNote && (
                <div style={{ fontSize: 11.5, color: "var(--steel)", marginTop: 3 }}>{line.priceNote}</div>
              )}
              {line.source === "work_order" && line.unit_price === "" && (
                <div style={{ fontSize: 11.5, color: "var(--hazard-dark)", marginTop: 3 }}>Ditambahkan di work order — isi harga, atau hapus jika tidak ditagih</div>
              )}
              </div>
            ))}
          </div>
          <button type="button" className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px", marginBottom: 18 }} onClick={addLine}>
            <Plus size={13} /> Tambah Jasa
          </button>

          <p style={{ fontSize: 12.5, color: "var(--steel)", marginBottom: 16 }}>
            {/* 22 Oct 2026 (Phase 21, Task C1) — jasa stay editable while DRAFT. */}
            Invoice dibuat sebagai Draf — jasa masih bisa diubah di halaman invoice sampai diterbitkan.
          </p>

          <div style={{ display: "flex", gap: 10 }}>
            <button className="btn-rust" type="submit" disabled={saving}>
              {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Buat Invoice"}
            </button>
            <button type="button" className="btn-ghost" onClick={onClose}>Batal</button>
          </div>
        </form>
      </div>
    </div>
  );
}

function VehicleEditCard({ vehicle, onSaved }: { vehicle: Vehicle; onSaved: () => void }) {
  const [editing, setEditing] = useState(false);
  // 18 Sep 2026 -- real, deliberate default: collapsed on load. This
  // card's own fields (rangka/mesin/BPKB/etc.) are read rarely, not
  // on every visit, and take up real vertical space above the
  // Estimasi/Work Order sections that matter far more often -- same
  // reasoning Riwayat Perubahan's own toggle-to-history pattern
  // already uses elsewhere in this file, just at the top level of
  // the whole card instead of one section within it.
  const [collapsed, setCollapsed] = useState(true);  
  // 12 Dec 2026 — Merek + Model from the vehicle list replace the free-text
  // Jenis Kendaraan / Type/Model boxes. An old free-text vehicle (brand "")
  // starts with a guess from its text when the guess is sure, and must have
  // Merek + Model picked before it saves — so each one is tidied the first
  // time anyone edits it.
  const { catalog, failed: catalogFailed, reload: reloadCatalog } = useVehicleCatalog();
  const isLegacy = !vehicle.brand;
  const [form, setForm] = useState<VehicleDraft>(() => vehicleToDraft(vehicle));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [problems, setProblems] = useState<Partial<Record<VehicleDraftField, string>>>({});

  function startEditing() {
    const picked = isLegacy ? guessBrandModel(vehicle.model, catalog) : { brand: vehicle.brand, model_name: vehicle.model_name };
    setProblems({});
    setForm({ ...vehicleToDraft(vehicle), ...picked });
    setError(null);
    setEditing(true);
  }

  // Catalog arrived after Edit was opened on an old vehicle: fill the guess once.
  useEffect(() => {
    if (editing && isLegacy && catalog && !form.brand) {
      const picked = guessBrandModel(vehicle.model, catalog);
      if (picked.brand) setForm((f) => ({ ...f, ...picked }));
    }
  }, [catalog]); // eslint-disable-line react-hooks/exhaustive-deps

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    const found = vehicleEditProblems(form, vehicle, catalog?.latest_year ?? new Date().getFullYear() + 1);
    setProblems(found);
    if (Object.keys(found).length > 0) {
      setError(found.brand || found.model_name
        ? "Pilih Merek dan Model dari daftar sebelum menyimpan."
        : "Belum tersimpan. Periksa data yang ditandai.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await vehiclesApi.update(vehicle.id, vehicleEditPayload(form));
      setEditing(false);
      setCollapsed(false);
      onSaved();
    } catch (err) {
      const errors = (err as { response?: { data?: { errors?: unknown } } })?.response?.data?.errors;
      const lines = vehicleEditErrors(errors);
      setError(lines.length > 0 ? lines.join(" ") : "Gagal menyimpan perubahan.");
    } finally {
      setSaving(false);
    }
  }

  const displayFields = [
    { label: "Nomor Plat", value: vehicle.plate_number },
    { label: "Jenis Kendaraan", value: vehicle.vehicle_type },
    { label: "Merek / Model", value: vehicle.brand
        ? `${vehicle.brand_label} ${vehicle.model_name}`
        : `${vehicle.model} — belum dipilih dari daftar (klik Edit)` },
    { label: "Tahun Pembuatan", value: vehicle.manufacture_year ? String(vehicle.manufacture_year) : "" },
    { label: "Jenis Bodi", value: vehicle.body_style },
    { label: "Warna", value: vehicle.color },
    { label: "No. Rangka", value: vehicle.chassis_number },
    { label: "No. Mesin", value: vehicle.engine_number },
    { label: "No. BPKB", value: vehicle.bpkb_number },
    { label: "STNK Berlaku Sampai", value: vehicle.registration_expiry ?? "" },
    { label: "KM Saat Ini", value: String(vehicle.current_odometer_km) },
  ];

    if (!editing) {
      return (
        <div className="card" style={{ marginBottom: 24 }}>
          <div
            onClick={() => setCollapsed(!collapsed)}
            style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: collapsed ? 0 : 14, cursor: "pointer" }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase" }}>
              {collapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
              Data Kendaraan
            </div>
            <button
              onClick={(e) => { e.stopPropagation(); startEditing(); }}
              className="btn-ghost" style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13 }}
            >
              <Pencil size={13} /> Edit
            </button>
          </div>
          {!collapsed && (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: 10 }}>
              {displayFields.map((f) => (
                <div key={f.label}>
                  <div style={{ fontSize: 11.5, color: "var(--steel)" }}>{f.label}</div>
                  <div className="mono" style={{ fontSize: 13.5 }}>{f.value || "—"}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      );
    }

  return (
    <form onSubmit={handleSave} className="card" style={{ marginBottom: 24 }}>
      <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 14 }}>Edit Data Kendaraan</div>
      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>
          {error}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: 14, marginBottom: 20 }}>
        <div>
          <label className="label" htmlFor="edit-vehicle-plate">Nomor Plat</label>
          <input id="edit-vehicle-plate" className="input" value={form.plate_number} style={problems.plate_number ? { borderColor: "var(--danger)" } : undefined}
            onChange={(e) => setForm({ ...form, plate_number: e.target.value })} />
          <FieldProblem text={problems.plate_number} />
        </div>
        {catalogFailed ? (
          <div style={{ gridColumn: "1 / -1", fontSize: 13, color: "var(--danger)" }}>
            Daftar merek kendaraan gagal dimuat.{" "}
            <button type="button" className="btn-ghost" onClick={reloadCatalog} style={{ fontSize: 12, padding: "2px 8px" }}>Coba lagi</button>
          </div>
        ) : (
          <BrandModelSelect
            idPrefix="edit-vehicle" brand={form.brand} modelName={form.model_name} catalog={catalog}
            onCatalogRefresh={reloadCatalog} disabled={saving} problems={{ brand: problems.brand, model_name: problems.model_name }}
            onChange={(next) => setForm({ ...form, ...next })}
          />
        )}
        {isLegacy && (
          <div style={{ gridColumn: "1 / -1", fontSize: 12.5, color: "var(--hazard-ink)", marginTop: -6 }}>
            Tertulis sebelumnya: &ldquo;{vehicle.model}&rdquo; — pilih Merek dan Model yang sesuai dari daftar.
          </div>
        )}
        <div>
          <label className="label" htmlFor="edit-vehicle-year">Tahun Pembuatan</label>
          <input id="edit-vehicle-year" className="input" inputMode="numeric" maxLength={4} placeholder="2018" value={form.manufacture_year}
            style={problems.manufacture_year ? { borderColor: "var(--danger)" } : undefined}
            onChange={(e) => setForm({ ...form, manufacture_year: e.target.value.replace(/\D/g, "") })} />
          <FieldProblem text={problems.manufacture_year} />
        </div>
        <div>
          {/* 20 Oct 2026 (Phase 21, Task 21.3) — the price class for Daftar
              Jasa. An old free-text value (e.g. "Compact") stays selectable
              until a real class is picked; the backend accepts it unchanged. */}
          <label className="label">Jenis Bodi (kelas harga jasa)</label>
          <select className="input" value={form.body_style} onChange={(e) => setForm({ ...form, body_style: e.target.value })}>
            <option value="">— Belum diisi —</option>
            {VEHICLE_CLASSES.map((c) => <option key={c} value={c}>{c}</option>)}
            {form.body_style && !isVehicleClass(form.body_style) && (
              <option value={form.body_style}>{form.body_style} (lama — pilih kelas baru)</option>
            )}
          </select>
        </div>
        <div>
          <label className="label">Warna</label>
          <input className="input" value={form.color} onChange={(e) => setForm({ ...form, color: e.target.value })} />
        </div>
        <div>
          <label className="label">No. Rangka</label>
          <input className="input" value={form.chassis_number} onChange={(e) => setForm({ ...form, chassis_number: e.target.value })} />
        </div>
        <div>
          <label className="label">No. Mesin</label>
          <input className="input" value={form.engine_number} onChange={(e) => setForm({ ...form, engine_number: e.target.value })} />
        </div>
        <div>
          <label className="label">No. BPKB</label>
          <input className="input" value={form.bpkb_number} onChange={(e) => setForm({ ...form, bpkb_number: e.target.value })} />
        </div>
        <div>
          <label className="label">STNK Berlaku Sampai</label>
          <input className="input" type="date" value={form.registration_expiry} onChange={(e) => setForm({ ...form, registration_expiry: e.target.value })} />
        </div>
        <div>
          <label className="label" htmlFor="edit-vehicle-km">KM Saat Ini</label>
          <input id="edit-vehicle-km" className="input" inputMode="numeric" value={form.current_odometer_km}
            style={problems.current_odometer_km ? { borderColor: "var(--danger)" } : undefined}
            onChange={(e) => setForm({ ...form, current_odometer_km: e.target.value })} />
          <FieldProblem text={problems.current_odometer_km} />
        </div>
      </div>
      <div style={{ display: "flex", gap: 8 }}>
        <button className="btn-rust" type="submit" disabled={saving}>
          {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
        </button>
        <button type="button" className="btn-ghost" disabled={saving} onClick={() => setEditing(false)}>
          Batal
        </button>
      </div>
    </form>
  );
}

function FieldProblem({ text }: { text?: string }) {
  return text ? <div role="alert" style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>{text}</div> : null;
}

function formatChangedAt(iso: string): string {
  return new Date(iso).toLocaleString("id-ID", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

// 27 Dec 2026 — savedAt (vehicle.updated_at): read the list again after an edit.
// It loaded once, so a change only showed after refreshing the page.
function VehicleHistorySection({ vehicleId, savedAt }: { vehicleId: string; savedAt: string }) {
  const [changes, setChanges] = useState<VehicleFieldChange[] | null>(null);

  useEffect(() => {
    let live = true;
    vehiclesApi.history(vehicleId).then((list) => { if (live) setChanges(list); });
    return () => { live = false; };
  }, [vehicleId, savedAt]);

  return (
    <div style={{ marginBottom: 24 }}>
      <h2 style={{ fontSize: 17, fontWeight: 700, marginBottom: 14 }}>Riwayat Perubahan</h2>
      {changes === null ? (
        <div style={{ color: "var(--steel)", fontSize: 13.5, display: "flex", alignItems: "center", gap: 8 }}>
          <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> Memuat riwayat…
        </div>
      ) : changes.length === 0 ? (
        <div className="card" style={{ color: "var(--steel)", fontSize: 13.5 }}>
          Belum ada perubahan tercatat untuk kendaraan ini.
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {changes.map((change) => (
            <div key={change.id} className="card">
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 10 }}>
                <span style={{ fontSize: 13, fontWeight: 600 }}>{change.field_label}</span>
                <span style={{ fontSize: 12, color: "var(--steel)" }}>{formatChangedAt(change.changed_at)}</span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 13.5, marginBottom: 8, flexWrap: "wrap" }}>
                <span style={{ color: "var(--danger)", textDecoration: "line-through" }}>
                  {change.old_value || "(kosong)"}
                </span>
                <span style={{ color: "var(--steel)" }}>→</span>
                <span style={{ color: "var(--workshop)", fontWeight: 600 }}>
                  {change.new_value || "(kosong)"}
                </span>
              </div>
              <div style={{ fontSize: 12, color: "var(--steel)" }}>
                Diubah oleh {change.changed_by_name ?? "Sistem"}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}


const WO_STATUS_LABEL: Record<WorkOrderStatus, string> = {
  OPEN: "Terbuka", IN_PROGRESS: "Dikerjakan", QC: "Pemeriksaan Kualitas", DONE: "Selesai", CANCELLED: "Dibatalkan",
};
const WO_STATUS_COLOR: Record<WorkOrderStatus, string> = {
  // Muted slate-blue, not var(--steel) — "Terbuka" was previously
  // indistinguishable from ordinary muted text since it shared the
  // exact same neutral gray. Deliberately kept lower-hierarchy than
  // var(--rust) (the CTA color) — informational, not competing for
  // attention with "Buat Estimasi"/"Buat Work Order".
  OPEN: "#4a6d94", IN_PROGRESS: "var(--rust)", QC: "#b5860b", DONE: "#2e7d4f", CANCELLED: "var(--danger)",
};
const WO_OPEN_STATUSES: WorkOrderStatus[] = ["OPEN", "IN_PROGRESS", "QC"];

// 27 Dec 2026 — why a button is off, as text: phones show no tooltip.
function WhyDisabled({ id, reason }: { id: string; reason: string }) {
  return (
    <p id={id} style={{ fontSize: 13, color: "var(--steel)", textAlign: "right", margin: "-6px 0 12px", overflowWrap: "anywhere" }}>
      {reason}
    </p>
  );
}

function WorkOrdersSection({
  vehicleId, disableCreate, disabledReason, onUnpaid, onActiveOrderChange,
}: {
  vehicleId: string;
  // Chris's own explicit ask, 1 Aug QA: a real gap surfaced live — a
  // vehicle already mid-repair still let SA create a second,
  // independent WorkOrder or Estimate for it. Proactive-only here —
  // the real enforcement is the matching 409 guard now added to both
  // WorkOrderListView.post() and EstimateListView.post() on the
  // backend; this just keeps SA from hitting that error in the
  // common case by disabling the button before the click happens.
  disableCreate?: boolean;
  disabledReason?: string;
  /** The server refused because of an open bill: this page knew too little. */
  onUnpaid: () => void;
  // Reports this section's own "is there an active WorkOrder right
  // now" state up to the parent, so EstimatesSection (a sibling, not
  // a child) can disable its own "Buat Estimasi" button in response
  // — the two sections each own their own fetched list, so this is
  // the simplest way to cross-inform them without a new shared API
  // call or lifting both lists wholesale into the parent.
  onActiveOrderChange?: (hasActive: boolean, activeNumber: string | null) => void;
}) {
  const router = useRouter();
  const [orders, setOrders] = useState<WorkOrderSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [unpaid, setUnpaid] = useState<UnpaidJobsReport | null>(null);
  const [showHistory, setShowHistory] = useState(false);

  const load = () => workOrdersApi.list(vehicleId).then(setOrders).finally(() => setLoading(false));
  useEffect(() => { load(); }, [vehicleId]);

  useEffect(() => {
    if (!onActiveOrderChange) return;
    const active = orders.find((wo) => WO_OPEN_STATUSES.includes(wo.status));
    onActiveOrderChange(!!active, active ? active.number : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orders]);

  const createAndOpen = async () => {
    setCreating(true); setCreateError(null);
    try {
      await create();
    } catch (err) {
      const report = unpaidJobsFromError(err);
      if (report) { setUnpaid(report); onUnpaid(); }
      else setCreateError(sheetErrorFrom(err, "Gagal membuat work order.").lines[0]);
    } finally {
      setCreating(false);
    }
  };

  const create = async (unpaidReason?: string) => {
    const made = await workOrdersApi.create(vehicleId, unpaidReason ? { unpaid_reason: unpaidReason } : {});
    router.push(`/dashboard/work-order-detail?id=${made.id}`);
  };

  // DONE orders are deliberately excluded here entirely, not just
  // hidden behind the toggle — a completed order's real, final form
  // is the ServiceRecord it promoted into via close(), which already
  // renders below in Riwayat Servis with its own "WO #N" link back
  // to this order. Showing it again here would be exactly the "two
  // disconnected sections for one job" Sansan flagged.
  const relevantOrders = orders.filter((wo) => wo.status !== "DONE");
  const activeOrders    = relevantOrders.filter((wo) => WO_OPEN_STATUSES.includes(wo.status));
  const cancelledOrders = relevantOrders.filter((wo) => wo.status === "CANCELLED");
  // CANCELLED-only history, not "everything non-active" — a
  // cancelled order genuinely has nowhere else to live (cancel()
  // never creates a ServiceRecord, only close() does), so it stays
  // real, visible history here rather than vanishing from the page.
  const visibleOrders = showHistory ? relevantOrders : activeOrders;

  return (
    <div style={{ marginBottom: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
        <h2 style={{ fontSize: 17, fontWeight: 700, display: "flex", alignItems: "center", gap: 8 }}>
          <ClipboardList size={16} /> Work Order
        </h2>
        <button
          className="btn-rust"
          onClick={createAndOpen}
          disabled={creating || disableCreate}
          aria-describedby={disableCreate && disabledReason ? "why-no-work-order" : undefined}
        >
          {creating ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <><Plus size={16} /> Buat Work Order</>}
        </button>
      </div>
      {disableCreate && disabledReason && <WhyDisabled id="why-no-work-order" reason={disabledReason} />}
      {createError && <p role="alert" style={{ color: "var(--danger)", fontSize: 13.5, margin: "0 0 12px" }}>{createError}</p>}
      {unpaid && <UnpaidJobsSheet report={unpaid} action="buat work order" onAllow={create} onClose={() => setUnpaid(null)} />}

      {loading ? (
        <div style={{ color: "var(--steel)", fontSize: 13.5 }}><Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /></div>
      ) : visibleOrders.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--steel)", padding: 24, fontSize: 13.5 }}>
          {showHistory ? "Belum ada work order yang dibatalkan." : "Tidak ada work order aktif saat ini."}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {visibleOrders.map((wo) => (
            <Link key={wo.id} href={`/dashboard/work-order-detail?id=${wo.id}`} className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 16px" }}>
              <span className="mono" style={{ fontSize: 13.5, fontWeight: 600 }}>WO #{wo.number}</span>
              <span style={{ fontSize: 11.5, fontWeight: 600, padding: "4px 12px", borderRadius: 20, color: "#fff", background: WO_STATUS_COLOR[wo.status] }}>
                {WO_STATUS_LABEL[wo.status]}
              </span>
            </Link>
          ))}
        </div>
      )}

      {cancelledOrders.length > 0 && (
        <button
          className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px", marginTop: 10 }}
          onClick={() => setShowHistory((v) => !v)}
        >
          {showHistory ? "Sembunyikan Riwayat Dibatalkan" : `Lihat Riwayat Dibatalkan (${cancelledOrders.length})`}
        </button>
      )}
    </div>
  );
}

const EST_STATUS_LABEL: Record<EstimateStatus, string> = {
  PENDING: "Menunggu Persetujuan", APPROVED: "Disetujui", REJECTED: "Ditolak",
};
const EST_STATUS_COLOR: Record<EstimateStatus, string> = {
  PENDING: "var(--rust)", APPROVED: "#2e7d4f", REJECTED: "var(--danger)",
};

function EstimatesSection({
  vehicleId, disableCreate, disabledReason, onUnpaid, onPendingChange,
}: {
  vehicleId: string;
  disableCreate?: boolean;
  disabledReason?: string;
  /** The server refused because of an open bill: this page knew too little. */
  onUnpaid: () => void;
  // Reports this section's own "is there a PENDING estimate right
  // now" state up to the parent, so WorkOrdersSection (a sibling)
  // can disable its own "Buat Work Order" button in response — same
  // cross-informing pattern as WorkOrdersSection's own
  // onActiveOrderChange, mirrored in the other direction.
  onPendingChange?: (hasPending: boolean, pendingNumber: string | null) => void;
}) {
  const router = useRouter();
  const [estimates, setEstimates] = useState<EstimateSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [unpaid, setUnpaid] = useState<UnpaidJobsReport | null>(null);
  const [showHistory, setShowHistory] = useState(false);

  const load = () => estimatesApi.list(vehicleId).then(setEstimates).finally(() => setLoading(false));
  useEffect(() => { load(); }, [vehicleId]);

  const pending = estimates.filter((e) => e.status === "PENDING");

  useEffect(() => {
    if (!onPendingChange) return;
    onPendingChange(pending.length > 0, pending.length > 0 ? pending[0].number : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [estimates]);

  const createDraft = async () => {
    setCreating(true); setCreateError(null);
    try {
      await create();
    } catch (err) {
      const report = unpaidJobsFromError(err);
      if (report) { setUnpaid(report); onUnpaid(); }
      else setCreateError(sheetErrorFrom(err, "Gagal membuat estimasi.").lines[0]);
    } finally {
      setCreating(false);
    }
  };

  const create = async (unpaidReason?: string) => {
    const made = await estimatesApi.create(vehicleId, unpaidReason);
    router.push(`/dashboard/estimate-detail?id=${made.id}`);
  };

  const history = estimates.filter((e) => e.status !== "PENDING");
  const visible = showHistory ? estimates : pending;

  return (
    <div style={{ marginBottom: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
        <h2 style={{ fontSize: 17, fontWeight: 700, display: "flex", alignItems: "center", gap: 8 }}>
          <FileSearch size={16} /> Estimasi
        </h2>
        <button
          className="btn-rust"
          onClick={createDraft}
          disabled={creating || disableCreate}
          aria-describedby={disableCreate && disabledReason ? "why-no-estimate" : undefined}
        >
          {creating ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <><Plus size={16} /> Buat Estimasi</>}
        </button>
      </div>
      {disableCreate && disabledReason && <WhyDisabled id="why-no-estimate" reason={disabledReason} />}
      {createError && <p role="alert" style={{ color: "var(--danger)", fontSize: 13.5, margin: "0 0 12px" }}>{createError}</p>}
      {unpaid && <UnpaidJobsSheet report={unpaid} action="buat estimasi" onAllow={create} onClose={() => setUnpaid(null)} />}

      {loading ? (
        <div style={{ color: "var(--steel)", fontSize: 13.5 }}><Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /></div>
      ) : visible.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--steel)", padding: 24, fontSize: 13.5 }}>
          {showHistory ? "Belum ada estimasi untuk kendaraan ini." : "Tidak ada estimasi yang menunggu persetujuan."}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {visible.map((est) => (
            <Link key={est.id} href={`/dashboard/estimate-detail?id=${est.id}`} className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 16px" }}>
              <span className="mono" style={{ fontSize: 13.5, fontWeight: 600 }}>EST #{est.number}</span>
              <span style={{ fontSize: 11, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: EST_STATUS_COLOR[est.status] }}>
                {EST_STATUS_LABEL[est.status]}
              </span>
            </Link>
          ))}
        </div>
      )}

      {history.length > 0 && (
        <button
          className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px", marginTop: 10 }}
          onClick={() => setShowHistory((v) => !v)}
        >
          {showHistory ? "Sembunyikan Riwayat Estimasi" : `Lihat Riwayat Estimasi (${history.length})`}
        </button>
      )}
    </div>
  );
}

// D1, 6 Aug — Made's own explicit ask: a letter linked to a vehicle
// should surface directly here, not just live in a separate mailroom
// page. Deliberately read-only (see the module-level comment at the
// top of this file for why "add" stays on /dashboard/letters).
function LinkedLettersSection({ vehicleId }: { vehicleId: string }) {
  const [letters, setLetters] = useState<IncomingLetter[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    lettersApi.listIncoming(vehicleId).then(setLetters).finally(() => setLoading(false));
  }, [vehicleId]);

  if (loading || letters.length === 0) return null;

  return (
    <div style={{ marginBottom: 24 }}>
      <h2 style={{ fontSize: 17, fontWeight: 700, marginBottom: 14, display: "flex", alignItems: "center", gap: 8 }}>
        <Inbox size={16} /> Surat Terkait
      </h2>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {letters.map((l) => (
          <a
            key={l.id} href={l.file} target="_blank" rel="noopener noreferrer"
            className="card" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 16px" }}
          >
            <div>
              <div style={{ fontSize: 13.5, fontWeight: 600 }}>{l.subject}</div>
              <div style={{ fontSize: 12, color: "var(--steel)" }}>Dari {l.sender}</div>
            </div>
            <span className="mono" style={{ fontSize: 12, color: "var(--steel)" }}>{formatDateID(l.received_date)}</span>
          </a>
        ))}
      </div>
    </div>
  );
}


// ── Vehicle Timeline ──────────────────────────────────────────────
// Sansan's "Digital Medical Record" mockup, built against what's
// already real: work_order_number/invoice_id/invoice_total all trace
// through existing reverse OneToOne relations, nothing new to
// validate with Made here — this is a restyle plus one new backend
// field (invoice_total), not a new data model.
//
// UpcomingServiceEntry is deliberately its own isolated component,
// not inline logic — the explicit reason: KM stays the sole trigger
// for the badge/color, by design (see the conversation that led
// here). If date-based prediction ever gets added later, it only
// ever appears as a second, clearly-labeled line inside THIS
// component — nothing else in the timeline needs to change.

function TimelineDot({ color, isLast, pulse }: { color: string; isLast: boolean; pulse?: boolean }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", width: 24, flexShrink: 0 }}>
      <div
        style={{
          width: 12, height: 12, borderRadius: "50%", background: color,
          border: "2px solid var(--paper)", boxShadow: "0 0 0 1px var(--line)",
          flexShrink: 0, marginTop: 4,
          animation: pulse ? "timeline-pulse 1.8s ease-in-out infinite" : undefined,
        }}
      />
      {!isLast && <div style={{ flex: 1, width: 2, background: "var(--line)", marginTop: 2, minHeight: 24 }} />}
    </div>
  );
}

function UpcomingServiceEntry({ vehicle, isLast }: { vehicle: Vehicle; isLast: boolean }) {
  const due = vehicle.is_due_for_service;
  const kmRemaining = vehicle.last_service_odometer_km != null
    ? Math.max(0, (vehicle.last_service_odometer_km + 5000) - vehicle.current_odometer_km)
    : null;

  return (
    <div style={{ display: "flex", gap: 12 }}>
      <TimelineDot color={due ? "var(--rust)" : "var(--hazard)"} isLast={isLast} pulse={due} />
      <div style={{ flex: 1, paddingBottom: 16 }}>
        <div className="card" style={{ background: "var(--paper-3)", border: `1.5px dashed ${due ? "var(--rust)" : "var(--steel-lt)"}` }}>
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 4 }}>
            Servis Berikutnya
          </div>
          {vehicle.last_service_odometer_km == null ? (
            <p style={{ fontSize: 13.5, color: "var(--steel)" }}>Belum ada data servis untuk memperkirakan jadwal berikutnya.</p>
          ) : due ? (
            <p style={{ fontSize: 14, fontWeight: 600, color: "var(--rust)" }}>
              Sudah waktunya servis — <span className="mono">{(vehicle.current_odometer_km - vehicle.last_service_odometer_km).toLocaleString("id-ID")} km</span> sejak servis terakhir.
            </p>
          ) : (
            <p style={{ fontSize: 14 }}>
              Sekitar <span className="mono" style={{ fontWeight: 600 }}>{kmRemaining?.toLocaleString("id-ID")} km</span> lagi (setiap 5.000 km).
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

function TimelineEntry({ record, isLast, onInvoice }: { record: ServiceRecord; isLast: boolean; onInvoice: (r: ServiceRecord) => void }) {
  const dotColor = record.invoice_id ? "#2e7d4f" : "var(--steel-lt)";

  return (
    <div style={{ display: "flex", gap: 12 }}>
      <TimelineDot color={dotColor} isLast={isLast} />
      <div style={{ flex: 1, paddingBottom: 16 }}>
        <div className="card">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 8 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <span className="mono" style={{ fontSize: 13, fontWeight: 600 }}>{formatDateID(record.service_date)}</span>
              {/* The actual fix for Sansan's "two disconnected
                  sections" review: when this record came from a
                  WorkOrder, link straight back to it here instead
                  of it also showing up as its own separate card
                  in the Work Order section above. One entry, one
                  link — not two unrelated cards for the same job. */}
              {record.work_order_number && (
                <Link
                  href={`/dashboard/work-order-detail?id=${record.work_order_id}`}
                  className="btn-ghost"
                  style={{ fontSize: 11, padding: "2px 8px", display: "inline-flex", alignItems: "center", gap: 4 }}
                >
                  <ClipboardList size={11} /> WO #{record.work_order_number}
                </Link>
              )}
              {/* 3 Sep 2026 — same real gap fix as EST-linking on
                  service.ts: mirrors the WO #N link immediately
                  above, one level further back in the same chain.
                  Lets a shop trace a service entry back to the
                  original quotation the customer approved, even
                  once the job has moved well past Estimasi. */}
              {record.estimate_number && (
                <Link
                  href={`/dashboard/estimate-detail?id=${record.estimate_id}`}
                  className="btn-ghost"
                  style={{ fontSize: 11, padding: "2px 8px", display: "inline-flex", alignItems: "center", gap: 4 }}
                >
                  <FileText size={11} /> EST #{record.estimate_number}
                </Link>
              )}

            </div>
            <span className="mono" style={{ fontSize: 13, color: "var(--steel)" }}>{record.odometer_km.toLocaleString("id-ID")} km</span>
          </div>
          {/* issue_description joins multiple job lines with \n
              (see WorkOrder.close()) — a plain <p> silently collapses
              those into one run-on line in HTML, invisible with a
              single job line but genuinely unreadable with several.
              Splitting and rendering each as its own line here fixes
              that without needing any backend change — the \n was
              always there, this just stops discarding it. */}
          {record.issue_description
            .split("\n")
            .filter((line) => line.trim() !== "")
            .map((line, idx, arr) => (
              <p
                key={idx}
                style={{
                  fontSize: 14, margin: 0,
                  marginBottom: idx < arr.length - 1 ? 3 : (record.parts_replaced ? 6 : 0),
                }}
              >
                {line}
              </p>
            ))}
          {record.parts_replaced && <p style={{ fontSize: 13, color: "var(--steel)" }}>Part diganti (catatan bebas): {record.parts_replaced}</p>}
          {record.notes && <p style={{ fontSize: 13, color: "var(--steel)", marginTop: 4 }}>{record.notes}</p>}
          <PartUsageDisplay record={record} />

          <div style={{ marginTop: 10, paddingTop: 10, borderTop: "1px solid var(--line)", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
            {record.invoice_id ? (
              <Link href={`/dashboard/invoice-detail?id=${record.invoice_id}`} className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px", display: "inline-flex", alignItems: "center", gap: 6 }}>
                <Receipt size={13} /> Lihat Invoice
              </Link>
            ) : (
              <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px" }} onClick={() => onInvoice(record)}>
                <FileText size={13} /> Buat Invoice
              </button>
            )}
            {record.invoice_total != null && (
              <span className="mono" style={{ fontSize: 14, fontWeight: 600 }}>
                Rp {Number(record.invoice_total).toLocaleString("id-ID")}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function VehicleTimeline({ vehicle, onInvoice }: { vehicle: Vehicle; onInvoice: (r: ServiceRecord) => void }) {
  const records = vehicle.service_records ?? [];

  return (
    <div>
      <style>{`
        @keyframes timeline-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }
      `}</style>
      <UpcomingServiceEntry vehicle={vehicle} isLast={records.length === 0} />
      {records.length === 0 ? (
        <div style={{ display: "flex", gap: 12 }}>
          <div style={{ width: 24, flexShrink: 0 }} />
          <div className="card" style={{ flex: 1, textAlign: "center", color: "var(--steel)", padding: 32 }}>
            Belum ada riwayat servis untuk kendaraan ini.
          </div>
        </div>
      ) : (
        records.map((r, idx) => (
          <TimelineEntry key={r.id} record={r} isLast={idx === records.length - 1} onInvoice={onInvoice} />
        ))
      )}
    </div>
  );
}

function VehicleDetailContent() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const vehicleId = searchParams.get("id") ?? "";
  const [vehicle, setVehicle] = useState<Vehicle | null>(null);
  const [loading, setLoading] = useState(true);
  const [invoicingRecord, setInvoicingRecord] = useState<ServiceRecord | null>(null);
  // Chris's own explicit ask, 1 Aug QA: one vehicle, one active job
  // at a time. Each holds the sibling section's own "is there
  // already one of these in flight" state, reported up via the
  // callback props below — neither section needs the other's full
  // fetched list, just this one boolean + the number to show in the
  // tooltip.
  const [activeWorkOrder, setActiveWorkOrder] = useState<{ has: boolean; number: string | null }>({ has: false, number: null });
  const [pendingEstimate, setPendingEstimate] = useState<{ has: boolean; number: string | null }>({ has: false, number: null });

  // 27 Dec 2026 — open bills on this vehicle: the notice, and whether the two
  // buttons can be used at all.
  const { page: unpaidJobs, reload: reloadUnpaidJobs } = useUnpaidJobs(vehicleId);
  const gate = newJobGate(unpaidJobs);

  const load = () => vehiclesApi.get(vehicleId).then(setVehicle).finally(() => setLoading(false));
  useEffect(() => {
    if (vehicleId) load();
  }, [vehicleId]);

  // 27 Dec 2026 — "Buat Invoice" from elsewhere (?tagih=<service record>)
  // opens the invoice form here, once.
  const billRecordId = searchParams.get("tagih");
  useEffect(() => {
    if (!vehicle || vehicle.id !== vehicleId || !billRecordId) return;
    const record = vehicle.service_records?.find((r) => r.id === billRecordId);
    if (record && !record.invoice_id) setInvoicingRecord(record);
    router.replace(`/dashboard/vehicle-detail?id=${vehicleId}`, { scroll: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [vehicle, billRecordId]);

  if (!vehicleId) {
    return <div style={{ color: "var(--danger)" }}>Kendaraan tidak ditemukan — tidak ada ID yang diberikan.</div>;
  }

  if (loading || !vehicle) {
    return <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>;
  }

  const stnkFields = [
    { label: "Jenis/Model", value: vehicle.body_style },
    { label: "Warna", value: vehicle.color },
    { label: "No. Rangka", value: vehicle.chassis_number },
    { label: "No. Mesin", value: vehicle.engine_number },
    { label: "No. BPKB", value: vehicle.bpkb_number },
  ].filter((f) => f.value);

  return (
    <div>
      <Link href="/dashboard/customers" style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13.5, color: "var(--steel)", marginBottom: 18 }}>
        <ArrowLeft size={14} /> Kembali ke Pelanggan &amp; Kendaraan
      </Link>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 8 }}>
        <div>
          <span className="mono" style={{ fontSize: 26, fontWeight: 700, background: "var(--ink)", color: "var(--paper)", padding: "5px 12px", borderRadius: 5, display: "inline-block" }}>
            {vehicle.plate_number}
          </span>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {vehicle.is_due_for_service && (
            <span className="pill due" style={{ fontSize: 13 }}><AlertTriangle size={13} /> Harus Segera Servis</span>
          )}
          {vehicle.is_registration_expiring_soon && (
            <span className="pill due" style={{ fontSize: 13 }}><Calendar size={13} /> STNK Segera Habis</span>
          )}
        </div>
      </div>

      <p style={{ color: "var(--steel)", fontSize: 14, marginBottom: 24 }}>
        {vehicle.model} · {vehicle.manufacture_year} · {vehicle.customer_name}
      </p>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 16, marginBottom: 16 }}>
        <div className="card">
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>KM Sekarang</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 600 }}>{vehicle.current_odometer_km.toLocaleString("id-ID")}</div>
        </div>
        <div className="card">
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>Servis Terakhir</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 600 }}>{formatDateID(vehicle.last_service_date)}</div>
        </div>
        <div className="card">
          <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>STNK Berlaku Sampai</div>
          <div className="mono" style={{ fontSize: 22, fontWeight: 600, color: vehicle.is_registration_expiring_soon ? "var(--danger)" : undefined }}>
            {formatDateID(vehicle.registration_expiry)}
          </div>
        </div>
      </div>

      <VehicleEditCard vehicle={vehicle} onSaved={load} />

      <VehicleHistorySection vehicleId={vehicle.id} savedAt={vehicle.updated_at} />

      <UnpaidJobsNotice page={unpaidJobs} />

      <EstimatesSection
        vehicleId={vehicle.id}
        // 18 Sep 2026 -- real fix: this used to read ONLY
        // activeWorkOrder.has, silently leaving "Buat Estimasi"
        // active while this vehicle already had its own PENDING
        // estimate -- a real, misleading primary CTA sitting fully
        // enabled next to "Menunggu Persetujuan", and the actual
        // cause of the repeated 409s. pendingEstimate.has was
        // already being tracked in this exact component's own
        // state (see onPendingChange right below, and
        // WorkOrdersSection's own disableCreate just past this) --
        // just never wired into THIS section's own button.
        disableCreate={activeWorkOrder.has || pendingEstimate.has || gate.disabled}
        onUnpaid={reloadUnpaidJobs}
        disabledReason={
          activeWorkOrder.has
            ? `Kendaraan ini sedang dikerjakan (WO #${activeWorkOrder.number})`
            : pendingEstimate.has
            ? `Kendaraan ini sudah punya estimasi menunggu persetujuan (EST #${pendingEstimate.number})`
            : gate.reason
        }
        onPendingChange={(has, number) => setPendingEstimate({ has, number })}
      />
      <WorkOrdersSection
        vehicleId={vehicle.id}
        disableCreate={activeWorkOrder.has || pendingEstimate.has || gate.disabled}
        onUnpaid={reloadUnpaidJobs}
        disabledReason={
          activeWorkOrder.has
            ? `Kendaraan ini sudah punya work order aktif (WO #${activeWorkOrder.number})`
            : pendingEstimate.has
            ? `Kendaraan ini punya estimasi menunggu persetujuan (EST #${pendingEstimate.number})`
            : gate.reason
        }
        onActiveOrderChange={(has, number) => setActiveWorkOrder({ has, number })}
      />

      <LinkedLettersSection vehicleId={vehicle.id} />

      {/* 13 Dec 2026 — Work Order photos, one folder per visit. */}
      <VehiclePhotoGallery vehicleId={vehicle.id} plate={vehicle.plate_number} />

      <h2 style={{ fontSize: 17, fontWeight: 700, marginBottom: 14, marginTop: 8, display: "flex", alignItems: "center", gap: 8 }}>
        <Wrench size={16} /> Riwayat Servis
      </h2>

      <VehicleTimeline vehicle={vehicle} onInvoice={setInvoicingRecord} />

      {invoicingRecord && (
        <CreateInvoiceModal
          record={invoicingRecord}
          onClose={() => setInvoicingRecord(null)}
          onCreated={(invoiceId) => router.push(`/dashboard/invoice-detail?id=${invoiceId}`)}
        />
      )}
    </div>
  );
}

// useSearchParams() requires a Suspense boundary on statically
// exported/prerendered pages — without this, the build fails.
export default function VehicleDetailPage() {
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <VehicleDetailContent />
    </Suspense>
  );
}
