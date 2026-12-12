"use client";
// =============================================================================
// === frontend/components/inventory/FitmentEditor.tsx ===
// =============================================================================
// 12 Dec 2026 — "Cocok untuk kendaraan" in the Tambah / Ubah Part form, from
// Pak Made's notes: brand -> model (Yaris, Avanza, Rush, Innova...) ->
// production years. One row per vehicle; "Semua model" for a whole brand; an
// empty year means open-ended ("2018–" = 2018 onwards). A model that is not
// listed is added for this shop with "+ Model baru" (no browser dialogs).
// The parent owns the rows and saves them (partsApi.setFitments) after the
// part itself is saved.
import { vehicleCatalogApi, VehicleCatalog } from "@/lib/api/service";
import { draftProblem, FitmentDraft, fitmentName, newDraftKey, yearRangeText } from "@/lib/fitment";
import { Loader2, Plus, X } from "lucide-react";
import { Fragment, useState } from "react";

const NEW_MODEL = "__new__";

const inputStyle = { minWidth: 0, width: "100%" } as const;

export default function FitmentEditor({
  drafts, onChange, catalog, onCatalogRefresh, showProblems, hasLegacy,
}: {
  drafts: FitmentDraft[];
  onChange: (drafts: FitmentDraft[]) => void;
  catalog: VehicleCatalog | null;
  onCatalogRefresh: () => Promise<void>;
  showProblems: boolean;
  hasLegacy: boolean;
}) {
  // The row (by key) whose "+ Model baru" box is open, and what is typed in it.
  const [addingFor, setAddingFor] = useState<string | null>(null);
  const [newModel, setNewModel] = useState("");
  const [addBusy, setAddBusy] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);

  const update = (key: string, patch: Partial<FitmentDraft>) =>
    onChange(drafts.map((d) => (d.key === key ? { ...d, ...patch } : d)));

  const brandLabel = (code: string) => catalog?.brands.find((b) => b.code === code)?.label ?? code;
  const modelsFor = (code: string, current: string) => {
    const models = catalog?.brands.find((b) => b.code === code)?.models ?? [];
    // Keep a stored model selectable even if the list no longer has it.
    return current && !models.some((m) => m.toLowerCase() === current.toLowerCase()) ? [current, ...models] : models;
  };

  const addRow = () => {
    const lastBrand = drafts.length > 0 ? drafts[drafts.length - 1].brand : "";
    onChange([...drafts, { key: newDraftKey(), brand: lastBrand, model: "", year_from: "", year_to: "" }]);
  };

  const confirmNewModel = async (d: FitmentDraft) => {
    const name = newModel.trim();
    if (!name) { setAddError("Isi nama model."); return; }
    setAddBusy(true); setAddError(null);
    try {
      const res = await vehicleCatalogApi.addModel(d.brand, name);
      await onCatalogRefresh();
      update(d.key, { model: res.name });
      setAddingFor(null); setNewModel("");
    } catch (err) {
      const msg = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setAddError(msg || "Gagal menambah model.");
    } finally {
      setAddBusy(false);
    }
  };

  const earliest = catalog?.earliest_year ?? 1950;
  const latest = catalog?.latest_year ?? new Date().getFullYear() + 1;
  const preview = drafts.filter((d) => d.brand && draftProblem(d, earliest, latest) === null);

  return (
    <fieldset style={{ border: "none", margin: 0, padding: 0, marginBottom: 14 }}>
      <legend className="label" style={{ padding: 0, marginBottom: 4 }}>Cocok untuk Kendaraan</legend>
      <p style={{ fontSize: 12, color: "var(--steel)", marginBottom: 10 }}>
        Satu part bisa cocok untuk beberapa model. Kosongkan tahun bila cocok untuk semua tahun.
      </p>

      {catalog === null ? (
        <div style={{ fontSize: 13, color: "var(--steel)", display: "flex", alignItems: "center", gap: 6, marginBottom: 10 }}>
          <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> Memuat daftar kendaraan…
        </div>
      ) : drafts.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--steel-lt)", marginBottom: 10 }}>Belum ada kendaraan yang dicatat untuk part ini.</p>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.1fr) minmax(0,1.4fr) minmax(0,0.8fr) minmax(0,0.8fr) 36px", gap: 6, alignItems: "center", marginBottom: 10 }}>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--ink-soft)" }}>Merek</span>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--ink-soft)" }}>Model</span>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--ink-soft)" }}>Tahun dari</span>
          <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--ink-soft)" }}>sampai</span>
          <span />
          {drafts.map((d, i) => {
            const n = i + 1;
            const problem = showProblems ? draftProblem(d, earliest, latest) : null;
            return (
              <Fragment key={d.key}>
                <select className="input" aria-label={`Merek baris ${n}`} value={d.brand} style={inputStyle}
                  aria-invalid={problem === "Pilih merek." || undefined}
                  onChange={(e) => { update(d.key, { brand: e.target.value, model: "" }); if (addingFor === d.key) setAddingFor(null); }}>
                  <option value="">Pilih…</option>
                  {catalog.brands.map((b) => <option key={b.code} value={b.code}>{b.label}</option>)}
                </select>
                <select className="input" aria-label={`Model baris ${n}`} value={addingFor === d.key ? NEW_MODEL : d.model}
                  disabled={!d.brand} style={inputStyle}
                  onChange={(e) => {
                    if (e.target.value === NEW_MODEL) { setAddingFor(d.key); setNewModel(""); setAddError(null); return; }
                    if (addingFor === d.key) setAddingFor(null);
                    update(d.key, { model: e.target.value });
                  }}>
                  <option value="">Semua model</option>
                  {modelsFor(d.brand, d.model).map((m) => <option key={m} value={m}>{m}</option>)}
                  {d.brand && <option value={NEW_MODEL}>+ Model baru…</option>}
                </select>
                <input className="input mono" aria-label={`Tahun dari baris ${n}`} inputMode="numeric" maxLength={4}
                  placeholder="—" value={d.year_from} style={inputStyle}
                  onChange={(e) => update(d.key, { year_from: e.target.value.replace(/\D/g, "") })} />
                <input className="input mono" aria-label={`Tahun sampai baris ${n}`} inputMode="numeric" maxLength={4}
                  placeholder="sekarang" value={d.year_to} style={inputStyle}
                  onChange={(e) => update(d.key, { year_to: e.target.value.replace(/\D/g, "") })} />
                <button type="button" className="btn-ghost" aria-label={`Hapus baris ${n}`} title="Hapus baris"
                  onClick={() => { onChange(drafts.filter((x) => x.key !== d.key)); if (addingFor === d.key) setAddingFor(null); }}
                  style={{ width: 36, height: 36, padding: 0, display: "flex", alignItems: "center", justifyContent: "center" }}>
                  <X size={14} />
                </button>

                {addingFor === d.key && (
                  <div style={{ gridColumn: "1 / -1", display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap", padding: "6px 0 4px" }}>
                    <input className="input" autoFocus aria-label={`Nama model baru ${brandLabel(d.brand)}`}
                      placeholder={`Model ${brandLabel(d.brand)} baru, mis. Agya GR`} value={newModel}
                      onChange={(e) => setNewModel(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); confirmNewModel(d); } }}
                      style={{ flex: "1 1 200px", minWidth: 0 }} />
                    <button type="button" className="btn-rust" disabled={addBusy} onClick={() => confirmNewModel(d)} style={{ fontSize: 13 }}>
                      {addBusy ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> : "Tambah"}
                    </button>
                    <button type="button" className="btn-ghost" onClick={() => setAddingFor(null)} style={{ fontSize: 13 }}>Batal</button>
                    {addError && <span role="alert" style={{ fontSize: 12, color: "var(--danger)", flexBasis: "100%" }}>{addError}</span>}
                  </div>
                )}
                {problem && (
                  <div role="alert" style={{ gridColumn: "1 / -1", fontSize: 12, color: "var(--danger)", marginTop: -2 }}>
                    Baris {n}: {problem}
                  </div>
                )}
              </Fragment>
            );
          })}
        </div>
      )}

      <button type="button" className="btn-ghost" onClick={addRow} disabled={catalog === null}
        style={{ fontSize: 13, display: "inline-flex", alignItems: "center", gap: 6, borderStyle: "dashed" }}>
        <Plus size={14} /> Tambah kendaraan
      </button>

      {hasLegacy && (
        <p style={{ fontSize: 12, color: "var(--hazard-ink)", marginTop: 8 }}>
          Baris merek di atas berasal dari Merk Kendaraan lama. Pilih modelnya bila perlu — tersimpan sebagai kecocokan saat Anda menyimpan.
        </p>
      )}

      {preview.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={{ fontSize: 12, color: "var(--steel)", marginBottom: 4 }}>Tampil di daftar part sebagai:</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 4 }}>
            {preview.map((d) => {
              const years = yearRangeText(d.year_from ? Number(d.year_from) : null, d.year_to ? Number(d.year_to) : null);
              return (
                <span key={d.key} style={{ background: "var(--workshop-lt)", color: "var(--workshop)", borderRadius: 4, padding: "2px 7px", fontSize: 12 }}>
                  {fitmentName(brandLabel(d.brand), d.model)}
                  {years && <b className="mono" style={{ fontWeight: 600, marginLeft: 4 }}>{years}</b>}
                </span>
              );
            })}
          </div>
        </div>
      )}
    </fieldset>
  );
}
