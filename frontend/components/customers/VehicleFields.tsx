"use client";
// =============================================================================
// === frontend/components/customers/VehicleFields.tsx ===
// =============================================================================
// 12 Dec 2026 — the vehicle fields of Tambah Pelanggan (part 2) and of
// "+ Kendaraan": exactly the same fields in both, one component. The parent
// owns the draft (lib/vehicleForm.ts) and decides when to show problems.
import { VEHICLE_CLASSES, VehicleCatalog } from "@/lib/api/service";
import { VehicleDraft, VehicleDraftField } from "@/lib/vehicleForm";
import { ChevronDown } from "lucide-react";
import { useState } from "react";
import BrandModelSelect from "./BrandModelSelect";

export default function VehicleFields({
  draft, onChange, catalog, onCatalogRefresh, problems, idPrefix, disabled,
}: {
  draft: VehicleDraft;
  onChange: (draft: VehicleDraft) => void;
  catalog: VehicleCatalog | null;
  onCatalogRefresh: () => Promise<void>;
  problems: Partial<Record<VehicleDraftField, string>>;
  idPrefix: string;
  disabled?: boolean;
}) {
  const [showPapers, setShowPapers] = useState(
    Boolean(draft.chassis_number || draft.engine_number || draft.bpkb_number),
  );
  const set = (patch: Partial<VehicleDraft>) => onChange({ ...draft, ...patch });
  const err = (f: VehicleDraftField) => problems[f]
    ? <div role="alert" style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>{problems[f]}</div>
    : null;
  const bad = (f: VehicleDraftField) => (problems[f] ? { borderColor: "var(--danger)" } : undefined);

  return (
    <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 12 }}>
      <div>
        <label className="label" htmlFor={`${idPrefix}-plate`}>Nomor Plat *</label>
        <input id={`${idPrefix}-plate`} className="input mono" value={draft.plate_number} disabled={disabled}
          placeholder="BP 1234 XY" autoComplete="off" style={{ fontWeight: 600, ...bad("plate_number") }}
          onChange={(e) => set({ plate_number: e.target.value.toUpperCase() })} />
        {err("plate_number")}
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-year`}>Tahun Pembuatan *</label>
        <input id={`${idPrefix}-year`} className="input mono" inputMode="numeric" maxLength={4} value={draft.manufacture_year}
          disabled={disabled} placeholder="2018" style={bad("manufacture_year")}
          onChange={(e) => set({ manufacture_year: e.target.value.replace(/\D/g, "") })} />
        {err("manufacture_year")}
      </div>

      <BrandModelSelect
        idPrefix={idPrefix} brand={draft.brand} modelName={draft.model_name} catalog={catalog}
        onCatalogRefresh={onCatalogRefresh} disabled={disabled}
        problems={{ brand: problems.brand, model_name: problems.model_name }}
        onChange={(next) => set(next)}
      />

      <div>
        {/* body_style is the price class for Daftar Jasa (Phase 21). */}
        <label className="label" htmlFor={`${idPrefix}-body`}>Jenis Bodi</label>
        <select id={`${idPrefix}-body`} className="input" value={draft.body_style} disabled={disabled}
          onChange={(e) => set({ body_style: e.target.value })}>
          <option value="">— Pilih kelas —</option>
          {VEHICLE_CLASSES.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-km`}>KM Saat Ini</label>
        <input id={`${idPrefix}-km`} className="input mono" inputMode="numeric" value={draft.current_odometer_km}
          disabled={disabled} placeholder="0" style={bad("current_odometer_km")}
          onChange={(e) => set({ current_odometer_km: e.target.value })} />
        {err("current_odometer_km")}
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-color`}>Warna</label>
        <input id={`${idPrefix}-color`} className="input" value={draft.color} disabled={disabled} placeholder="Silver"
          onChange={(e) => set({ color: e.target.value })} />
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-stnk`}>STNK Berlaku Sampai</label>
        <input id={`${idPrefix}-stnk`} className="input" type="date" value={draft.registration_expiry} disabled={disabled}
          onChange={(e) => set({ registration_expiry: e.target.value })} />
      </div>

      <div style={{ gridColumn: "1 / -1" }}>
        <button type="button" onClick={() => setShowPapers(!showPapers)} aria-expanded={showPapers}
          style={{ background: "none", border: "none", display: "flex", alignItems: "center", gap: 6, fontSize: 13, color: "var(--steel)", padding: "4px 0", cursor: "pointer" }}>
          <ChevronDown size={14} style={{ transform: showPapers ? "rotate(180deg)" : "none", transition: "transform 0.15s" }} />
          Data surat kendaraan (opsional): No. Rangka, No. Mesin, No. BPKB
        </button>
      </div>
      {showPapers && (
        <>
          <div>
            <label className="label" htmlFor={`${idPrefix}-chassis`}>No. Rangka</label>
            <input id={`${idPrefix}-chassis`} className="input mono" value={draft.chassis_number} disabled={disabled}
              onChange={(e) => set({ chassis_number: e.target.value.toUpperCase() })} />
          </div>
          <div>
            <label className="label" htmlFor={`${idPrefix}-engine`}>No. Mesin</label>
            <input id={`${idPrefix}-engine`} className="input mono" value={draft.engine_number} disabled={disabled}
              onChange={(e) => set({ engine_number: e.target.value.toUpperCase() })} />
          </div>
          <div>
            <label className="label" htmlFor={`${idPrefix}-bpkb`}>No. BPKB</label>
            <input id={`${idPrefix}-bpkb`} className="input mono" value={draft.bpkb_number} disabled={disabled}
              onChange={(e) => set({ bpkb_number: e.target.value.toUpperCase() })} />
          </div>
        </>
      )}
    </div>
  );
}
