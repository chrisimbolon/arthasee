"use client";
// =============================================================================
// === frontend/components/customers/AddVehicleModal.tsx ===
// =============================================================================
// 12 Dec 2026 — "+ Kendaraan" on a customer row of Pelanggan & Kendaraan.
// The owner is already known (no customer picker); the fields are exactly
// part 2 of Tambah Pelanggan (VehicleFields).
import { Vehicle, vehiclesApi } from "@/lib/api/service";
import { useVehicleCatalog } from "@/lib/useVehicleCatalog";
import {
  apiFieldErrors, draftToPayload, emptyVehicleDraft, VehicleDraft, vehicleDraftProblems,
} from "@/lib/vehicleForm";
import { Loader2, X } from "lucide-react";
import { FormEvent, useState } from "react";
import VehicleFields from "./VehicleFields";

export default function AddVehicleModal({
  owner, onClose, onCreated,
}: {
  owner: { id: string; name: string; vehicleCount: number };
  onClose: () => void;
  onCreated: (vehicle: Vehicle) => void;
}) {
  const { catalog, failed: catalogFailed, reload } = useVehicleCatalog();
  const [draft, setDraft] = useState<VehicleDraft>(emptyVehicleDraft());
  const [showProblems, setShowProblems] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  const problems = vehicleDraftProblems(draft, catalog?.latest_year ?? new Date().getFullYear() + 1);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setShowProblems(true);
    if (Object.keys(problems).length > 0) {
      setErrors(["Periksa isian yang ditandai merah."]);
      return;
    }
    setSaving(true); setErrors([]);
    try {
      const vehicle = await vehiclesApi.create({ customer: owner.id, ...draftToPayload(draft) });
      onCreated(vehicle);
      onClose();
    } catch (err) {
      const data = (err as { response?: { data?: { message?: string; errors?: unknown } } })?.response?.data;
      const lines = apiFieldErrors(data?.errors);
      setErrors(lines.length > 0 ? lines : [data?.message || "Gagal menyimpan kendaraan. Coba lagi."]);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "flex-start", justifyContent: "center", zIndex: 100, overflowY: "auto", padding: "32px 16px" }}>
      <div role="dialog" aria-modal="true" aria-labelledby="add-vehicle-title" className="card"
        style={{ width: "min(700px, 100%)", background: "var(--paper-3)", boxSizing: "border-box" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
          <h2 id="add-vehicle-title" style={{ fontSize: 18, fontWeight: 700 }}>Tambah Kendaraan</h2>
          <button type="button" onClick={onClose} aria-label="Tutup" style={{ background: "none", border: "none", display: "flex", padding: 8 }}><X size={18} /></button>
        </div>
        <div style={{ background: "var(--paper)", borderRadius: 6, padding: "10px 12px", fontSize: 14, marginBottom: 14 }}>
          <span style={{ color: "var(--steel)" }}>Pemilik:</span> <b>{owner.name}</b>
          <span style={{ color: "var(--steel)" }}> · {owner.vehicleCount} kendaraan</span>
        </div>

        {errors.length > 0 && (
          <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>
            {errors.map((m) => <div key={m}>{m}</div>)}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          {catalogFailed ? (
            <div style={{ fontSize: 13, color: "var(--danger)" }}>
              Daftar merek kendaraan gagal dimuat.{" "}
              <button type="button" className="btn-ghost" onClick={reload} style={{ fontSize: 12, padding: "2px 8px" }}>Coba lagi</button>
            </div>
          ) : (
            <VehicleFields draft={draft} onChange={setDraft} catalog={catalog} onCatalogRefresh={reload}
              problems={showProblems ? problems : {}} idPrefix="add-vehicle" disabled={saving} />
          )}
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, flexWrap: "wrap", borderTop: "1px solid var(--line)", paddingTop: 16, marginTop: 18 }}>
            <button type="button" className="btn-ghost" onClick={onClose} disabled={saving}>Batal</button>
            <button type="submit" className="btn-rust" disabled={saving || catalog === null}
              style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              {saving && <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />}
              Simpan Kendaraan
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
