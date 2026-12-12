"use client";
// =============================================================================
// === frontend/components/customers/BrandModelSelect.tsx ===
// =============================================================================
// 12 Dec 2026 — Merek ▾ + Model ▾ for a vehicle, from the same list as part
// fitment (apps/inventory/vehicle_catalog.py plus the shop's own models).
// No free text: a model that is not listed is added for this shop with
// "+ Model baru…" (an inline box, no browser dialog), then selected.
// Renders two grid cells (Merek, Model) so it drops into a 2-column form;
// the "+ Model baru" box spans the full row.
import { vehicleCatalogApi, VehicleCatalog } from "@/lib/api/service";
import { Loader2 } from "lucide-react";
import { useState } from "react";

const NEW_MODEL = "__new__";

export default function BrandModelSelect({
  brand, modelName, catalog, onCatalogRefresh, onChange, problems, idPrefix, disabled,
}: {
  brand: string;
  modelName: string;
  catalog: VehicleCatalog | null;
  onCatalogRefresh: () => Promise<void>;
  onChange: (next: { brand: string; model_name: string }) => void;
  problems?: { brand?: string; model_name?: string };
  idPrefix: string;
  disabled?: boolean;
}) {
  const [adding, setAdding] = useState(false);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const current = catalog?.brands.find((b) => b.code === brand);
  const models = current?.models ?? [];
  // Keep a stored model selectable even if the list no longer has it.
  const options = modelName && !models.some((m) => m.toLowerCase() === modelName.toLowerCase())
    ? [modelName, ...models] : models;

  const confirmNew = async () => {
    const name = newName.trim();
    if (!name) { setError("Isi nama model."); return; }
    setBusy(true); setError(null);
    try {
      const res = await vehicleCatalogApi.addModel(brand, name);
      await onCatalogRefresh();
      onChange({ brand, model_name: res.name });
      setAdding(false); setNewName("");
    } catch (err) {
      const msg = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setError(msg || "Gagal menambah model.");
    } finally {
      setBusy(false);
    }
  };

  const invalidStyle = (bad?: string) => (bad ? { borderColor: "var(--danger)" } : undefined);

  return (
    <>
      <div>
        <label className="label" htmlFor={`${idPrefix}-brand`}>Merek *</label>
        <select id={`${idPrefix}-brand`} className="input" value={brand} disabled={disabled || catalog === null}
          aria-invalid={problems?.brand ? true : undefined} style={invalidStyle(problems?.brand)}
          onChange={(e) => { setAdding(false); onChange({ brand: e.target.value, model_name: "" }); }}>
          <option value="">{catalog === null ? "Memuat…" : "Pilih merek…"}</option>
          {catalog?.brands.map((b) => <option key={b.code} value={b.code}>{b.label}</option>)}
        </select>
        {problems?.brand && <div role="alert" style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>{problems.brand}</div>}
      </div>
      <div>
        <label className="label" htmlFor={`${idPrefix}-model`}>Model *</label>
        <select id={`${idPrefix}-model`} className="input" value={adding ? NEW_MODEL : modelName}
          disabled={disabled || !brand}
          aria-invalid={problems?.model_name ? true : undefined} style={invalidStyle(problems?.model_name)}
          onChange={(e) => {
            if (e.target.value === NEW_MODEL) { setAdding(true); setNewName(""); setError(null); return; }
            setAdding(false);
            onChange({ brand, model_name: e.target.value });
          }}>
          <option value="">{brand ? "Pilih model…" : "Pilih merek dulu"}</option>
          {options.map((m) => <option key={m} value={m}>{m}</option>)}
          {brand && <option value={NEW_MODEL}>+ Model baru…</option>}
        </select>
        {problems?.model_name && <div role="alert" style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>{problems.model_name}</div>}
      </div>
      {adding && (
        <div style={{ gridColumn: "1 / -1", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <input className="input" autoFocus aria-label={`Nama model ${current?.label ?? ""} baru`}
            placeholder={`Model ${current?.label ?? ""} baru, mis. Agya GR`} value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); confirmNew(); } }}
            style={{ flex: "1 1 220px", minWidth: 0 }} />
          <button type="button" className="btn-rust" disabled={busy} onClick={confirmNew} style={{ fontSize: 13 }}>
            {busy ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> : "Tambah"}
          </button>
          <button type="button" className="btn-ghost" onClick={() => setAdding(false)} style={{ fontSize: 13 }}>Batal</button>
          {error && <span role="alert" style={{ fontSize: 12, color: "var(--danger)", flexBasis: "100%" }}>{error}</span>}
        </div>
      )}
    </>
  );
}
