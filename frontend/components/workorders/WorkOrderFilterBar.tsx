"use client";
// 26 Dec 2026 — the dropdowns above the Work Order list. On a laptop they are
// one row; on a phone they open under a "Filter" button (.wo-filters in
// globals.css). The page owns the values (they live in the URL).
import { WorkOrderFilterOptions, workOrderMasterListApi } from "@/lib/api/workorders";
import { activeFilterCount, DATE_OPTIONS, DatePreset, NO_FILTERS, PAYMENT_OPTIONS, WorkOrderFilters } from "@/lib/workOrderFilters";
import { SlidersHorizontal, X } from "lucide-react";
import { useEffect, useState } from "react";

function Pick({ label, value, onChange, disabled, children }: {
  label: string; value: string; onChange: (value: string) => void; disabled?: boolean; children: React.ReactNode;
}) {
  return (
    <label className="wo-filter">
      <span className="wo-filter-label">{label}</span>
      <select className={`input${value ? " wo-filter-on" : ""}`} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
    </label>
  );
}

export default function WorkOrderFilterBar({ filters, onChange }: {
  filters: WorkOrderFilters;
  onChange: (next: WorkOrderFilters) => void;
}) {
  const [options, setOptions] = useState<WorkOrderFilterOptions>({ mechanics: [], brands: [] });
  const [open, setOpen] = useState(false);
  // If this fails the other dropdowns still work.
  useEffect(() => { workOrderMasterListApi.filterOptions().then(setOptions).catch(() => {}); }, []);

  const set = (change: Partial<WorkOrderFilters>) => onChange({ ...filters, ...change });
  const count = activeFilterCount(filters);
  const models = options.brands.find((b) => b.code === filters.merek)?.models ?? [];
  // A value from the URL that isn't in the list (yet) must not look like "Semua".
  const missingMechanic = filters.mekanik && filters.mekanik !== "none" && !options.mechanics.some((m) => m.id === filters.mekanik);
  const missingBrand = filters.merek && !options.brands.some((b) => b.code === filters.merek);
  const missingModel = filters.model && !models.includes(filters.model);

  return (
    <div className="wo-filters">
      <button type="button" className="btn-ghost wo-filters-toggle" aria-expanded={open} aria-controls="wo-filters-panel" onClick={() => setOpen(!open)}>
        <SlidersHorizontal size={16} aria-hidden="true" /> Filter{count > 0 && <span className="wo-filters-count">{count}</span>}
      </button>

      <div id="wo-filters-panel" className={`wo-filters-panel${open ? " wo-filters-panel--open" : ""}`}>
        <Pick label="Mekanik" value={filters.mekanik} onChange={(mekanik) => set({ mekanik })}>
          <option value="">Semua mekanik</option>
          <option value="none">Belum ada mekanik</option>
          {missingMechanic && <option value={filters.mekanik}>Mekanik terpilih</option>}
          {options.mechanics.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
        </Pick>

        <Pick label="Tanggal WO" value={filters.tanggal} onChange={(v) => set({ tanggal: v as DatePreset, dari: "", sampai: "" })}>
          <option value="">Semua tanggal</option>
          {DATE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </Pick>

        <Pick label="Pembayaran" value={filters.bayar} onChange={(bayar) => set({ bayar })}>
          <option value="">Semua pembayaran</option>
          {PAYMENT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </Pick>

        <Pick label="Merek" value={filters.merek} onChange={(merek) => set({ merek, model: "" })}>
          <option value="">Semua merek</option>
          {missingBrand && <option value={filters.merek}>{filters.merek}</option>}
          {options.brands.map((b) => <option key={b.code} value={b.code}>{b.label}</option>)}
        </Pick>

        <Pick label="Model" value={filters.model} disabled={!filters.merek} onChange={(model) => set({ model })}>
          <option value="">{filters.merek ? "Semua model" : "Pilih merek dulu"}</option>
          {missingModel && <option value={filters.model}>{filters.model}</option>}
          {models.map((m) => <option key={m} value={m}>{m}</option>)}
        </Pick>

        {filters.tanggal === "pilih" && (
          <div className="wo-filter-dates">
            <label className="wo-filter">
              <span className="wo-filter-label">Dari</span>
              <input className="input" type="date" value={filters.dari} onChange={(e) => set({ dari: e.target.value })} />
            </label>
            <label className="wo-filter">
              <span className="wo-filter-label">Sampai</span>
              <input className="input" type="date" value={filters.sampai} onChange={(e) => set({ sampai: e.target.value })} />
            </label>
          </div>
        )}
      </div>

      {count > 0 && (
        <button type="button" className="wo-filters-clear" onClick={() => onChange(NO_FILTERS)}>
          <X size={14} aria-hidden="true" /> Hapus filter
        </button>
      )}
    </div>
  );
}
