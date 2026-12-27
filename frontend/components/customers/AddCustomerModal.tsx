"use client";
// =============================================================================
// === frontend/components/customers/AddCustomerModal.tsx ===
// =============================================================================
// 12 Dec 2026 — Tambah Pelanggan, one form in two parts: "1 · Pelanggan" and
// "2 · Kendaraan pertama" (nearly every walk-in comes with a car). Ticking
// "Belum ada kendaraan" saves the customer alone. Both are saved by one
// request (POST /api/customers/with-vehicle/): a refused car (plate already
// registered, say) saves nothing, so trying again never duplicates the
// customer.
import { Customer, customersApi, CustomerType, Vehicle } from "@/lib/api/service";
import { useVehicleCatalog } from "@/lib/useVehicleCatalog";
import {
  apiFieldErrors, draftToPayload, emptyVehicleDraft, tidyPlate, VehicleDraft, vehicleDraftProblems,
} from "@/lib/vehicleForm";
import { Loader2, X } from "lucide-react";
import { usePriceGroups } from "@/lib/api/priceGroups";
import { FormEvent, useState } from "react";
import PriceGroupPicker from "./PriceGroupPicker";
import VehicleFields from "./VehicleFields";

export default function AddCustomerModal({
  onClose, onCreated,
}: {
  onClose: () => void;
  onCreated: (customer: Customer, vehicle: Vehicle | null) => void;
}) {
  const { catalog, failed: catalogFailed, reload } = useVehicleCatalog();
  const [customer, setCustomer] = useState({
    name: "", phone: "", email: "", customer_type: "INDIVIDUAL" as CustomerType,
    price_group: null as string | null, stnkSame: true, stnk_name: "",
  });
  const priceGroups = usePriceGroups();
  const [noVehicle, setNoVehicle] = useState(false);
  const [vehicle, setVehicle] = useState<VehicleDraft>(emptyVehicleDraft());
  const [showProblems, setShowProblems] = useState(false);
  const [saving, setSaving] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  const latestYear = catalog?.latest_year ?? new Date().getFullYear() + 1;
  const vehicleProblems = noVehicle ? {} : vehicleDraftProblems(vehicle, latestYear);
  const nameProblem = customer.name.trim() ? null : "Isi nama pelanggan.";
  const brandLabel = catalog?.brands.find((b) => b.code === vehicle.brand)?.label ?? "";

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setShowProblems(true);
    if (nameProblem || Object.keys(vehicleProblems).length > 0) {
      setErrors(["Periksa isian yang ditandai merah."]);
      return;
    }
    setSaving(true); setErrors([]);
    try {
      const res = await customersApi.createWithVehicle({
        customer: {
          name: customer.name.trim(),
          phone: customer.phone.trim(),
          email: customer.email.trim(),
          customer_type: customer.customer_type,
          price_group: customer.price_group,
          stnk_name: customer.stnkSame ? "" : customer.stnk_name.trim(),
        },
        vehicle: noVehicle ? null : draftToPayload(vehicle),
      });
      onCreated(res.customer, res.vehicle);
      onClose();
    } catch (err) {
      const data = (err as { response?: { data?: { message?: string; errors?: { customer?: unknown; vehicle?: unknown } } } })
        ?.response?.data;
      const lines = [
        ...apiFieldErrors(data?.errors?.customer).map((m) => `Pelanggan: ${m}`),
        ...apiFieldErrors(data?.errors?.vehicle).map((m) => `Kendaraan: ${m}`),
      ];
      setErrors(lines.length > 0 ? lines : [data?.message || "Gagal menyimpan. Coba lagi."]);
    } finally {
      setSaving(false);
    }
  };

  const pill = (value: CustomerType, label: string) => {
    const on = customer.customer_type === value;
    return (
      <label style={{
        flex: 1, display: "flex", gap: 8, alignItems: "center", cursor: "pointer", fontWeight: 600, fontSize: 14,
        borderRadius: 6, padding: on ? "8px 11px" : "8.5px 11.5px",
        border: on ? "2px solid var(--rust)" : "1px solid var(--line)",
        background: on ? "var(--rust-light)" : "transparent", color: on ? "var(--rust-dark)" : "var(--ink)",
      }}>
        <input type="radio" name="customer_type" checked={on} disabled={saving}
          onChange={() => setCustomer({ ...customer, customer_type: value, price_group: null })}
          style={{ accentColor: "var(--rust)", width: 16, height: 16, margin: 0 }} />
        {label}
      </label>
    );
  };

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "flex-start", justifyContent: "center", zIndex: 100, overflowY: "auto", padding: "32px 16px" }}>
      <div role="dialog" aria-modal="true" aria-labelledby="add-customer-title" className="card"
        style={{ width: "min(700px, 100%)", background: "var(--paper-3)", boxSizing: "border-box" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 16 }}>
          <h2 id="add-customer-title" style={{ fontSize: 18, fontWeight: 700 }}>Tambah Pelanggan</h2>
          <button type="button" onClick={onClose} aria-label="Tutup" style={{ background: "none", border: "none", display: "flex", padding: 8 }}><X size={18} /></button>
        </div>

        {errors.length > 0 && (
          <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>
            {errors.map((m) => <div key={m}>{m}</div>)}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          <fieldset style={{ border: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 12 }}>
            <legend style={{ fontSize: 15, fontWeight: 700, padding: 0, marginBottom: 8 }}>1 · Pelanggan</legend>
            <div>
              <label className="label" htmlFor="new-customer-name">Nama Pelanggan *</label>
              <input id="new-customer-name" className="input" value={customer.name} disabled={saving} autoFocus
                placeholder="Nama lengkap atau nama instansi"
                aria-invalid={showProblems && nameProblem ? true : undefined}
                style={showProblems && nameProblem ? { borderColor: "var(--danger)" } : undefined}
                onChange={(e) => setCustomer({ ...customer, name: e.target.value })} />
              {showProblems && nameProblem && <div role="alert" style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>{nameProblem}</div>}
            </div>
            <div role="radiogroup" aria-label="Jenis pelanggan" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {pill("INDIVIDUAL", "Perorangan")}
              {pill("INSTITUTIONAL", "Institusi/Tender")}
            </div>
            <PriceGroupPicker settings={priceGroups} customerType={customer.customer_type} value={customer.price_group}
              onChange={(id) => setCustomer({ ...customer, price_group: id })} disabled={saving} />
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
              <div>
                <label className="label" htmlFor="new-customer-phone">Telepon / WhatsApp</label>
                <input id="new-customer-phone" className="input mono" type="tel" value={customer.phone} disabled={saving}
                  placeholder="08xxxxxxxxxx" onChange={(e) => setCustomer({ ...customer, phone: e.target.value })} />
              </div>
              <div>
                <label className="label" htmlFor="new-customer-email">Email</label>
                <input id="new-customer-email" className="input" type="email" value={customer.email} disabled={saving}
                  placeholder="opsional" onChange={(e) => setCustomer({ ...customer, email: e.target.value })} />
              </div>
            </div>
            <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 14 }}>
              <input type="checkbox" checked={customer.stnkSame} disabled={saving}
                onChange={(e) => setCustomer({ ...customer, stnkSame: e.target.checked })}
                style={{ accentColor: "var(--rust)", width: 16, height: 16, margin: 0 }} />
              Nama di STNK sama dengan nama pelanggan
            </label>
            {!customer.stnkSame && (
              <div>
                <label className="label" htmlFor="new-customer-stnk">Nama di STNK</label>
                <input id="new-customer-stnk" className="input" value={customer.stnk_name} disabled={saving}
                  onChange={(e) => setCustomer({ ...customer, stnk_name: e.target.value })} />
              </div>
            )}
          </fieldset>

          <fieldset style={{ border: "none", margin: "18px 0 0", padding: "16px 0 0", borderTop: "1px solid var(--line)", display: "flex", flexDirection: "column", gap: 12 }}>
            <legend style={{ fontSize: 15, fontWeight: 700, padding: 0, marginBottom: 8 }}>2 · Kendaraan pertama</legend>
            <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 14, color: "var(--ink-soft)" }}>
              <input type="checkbox" checked={noVehicle} disabled={saving} onChange={(e) => setNoVehicle(e.target.checked)}
                style={{ accentColor: "var(--rust)", width: 16, height: 16, margin: 0 }} />
              Belum ada kendaraan — simpan pelanggannya saja
            </label>
            {!noVehicle && (catalogFailed ? (
              <div style={{ fontSize: 13, color: "var(--danger)" }}>
                Daftar merek kendaraan gagal dimuat.{" "}
                <button type="button" className="btn-ghost" onClick={reload} style={{ fontSize: 12, padding: "2px 8px" }}>Coba lagi</button>
              </div>
            ) : (
              <>
                <VehicleFields draft={vehicle} onChange={setVehicle} catalog={catalog} onCatalogRefresh={reload}
                  problems={showProblems ? vehicleProblems : {}} idPrefix="new-customer-vehicle" disabled={saving} />
                {customer.name.trim() && vehicle.plate_number.trim() && vehicle.brand && vehicle.model_name && (
                  <div style={{ background: "var(--paper)", borderRadius: 6, padding: "9px 12px", fontSize: 13, color: "var(--ink-soft)" }}>
                    Tampil di daftar sebagai: <b>{customer.name.trim()}</b> →{" "}
                    <span className="mono" style={{ fontWeight: 600 }}>{tidyPlate(vehicle.plate_number)}</span>{" "}
                    {brandLabel} {vehicle.model_name}{vehicle.manufacture_year ? ` (${vehicle.manufacture_year})` : ""}
                  </div>
                )}
              </>
            ))}
          </fieldset>

          <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, flexWrap: "wrap", borderTop: "1px solid var(--line)", paddingTop: 16, marginTop: 18 }}>
            <button type="button" className="btn-ghost" onClick={onClose} disabled={saving}>Batal</button>
            <button type="submit" className="btn-rust" disabled={saving || (!noVehicle && catalog === null)}
              style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              {saving && <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />}
              {noVehicle ? "Simpan Pelanggan" : "Simpan Pelanggan & Kendaraan"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
