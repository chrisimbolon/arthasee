// =============================================================================
// === frontend/lib/fitment.ts ===
// =============================================================================
// 12 Dec 2026 — "Cocok untuk kendaraan" (part fitment). Helpers for the part
// form's row editor: turning API rows into editable drafts and back,
// checking a draft before it is sent, and spotting whether anything changed
// (the form only saves fitment when it did). The real checks run on the
// backend (apps/inventory/fitment.py); these only catch mistakes early.
import type { PartFitment, PartFitmentInput } from "@/lib/api/service";

/** One editable row. Years stay strings while typing ("" = open). */
export interface FitmentDraft {
  key: string;
  brand: string;
  model: string;     // "" = semua model
  year_from: string;
  year_to: string;
}

let nextKey = 0;
export function newDraftKey(): string {
  nextKey += 1;
  return `fit-${nextKey}`;
}

export function draftsFrom(fitments: PartFitment[] | undefined): FitmentDraft[] {
  return (fitments ?? []).map((f) => ({
    key: newDraftKey(),
    brand: f.brand,
    model: f.model,
    year_from: f.year_from === null ? "" : String(f.year_from),
    year_to: f.year_to === null ? "" : String(f.year_to),
  }));
}

function toYear(value: string): number | null {
  const v = value.trim();
  return v === "" ? null : Number(v);
}

export function draftsToInput(drafts: FitmentDraft[]): PartFitmentInput[] {
  return drafts.map((d) => ({
    brand: d.brand,
    model: d.model.trim(),
    year_from: toYear(d.year_from),
    year_to: toYear(d.year_to),
  }));
}

/** True when the drafts describe something different from `original`. */
export function fitmentChanged(drafts: FitmentDraft[], original: PartFitment[] | undefined): boolean {
  const norm = (rows: PartFitmentInput[]) =>
    JSON.stringify(rows.map((r) => [r.brand, r.model.toLowerCase(), r.year_from, r.year_to]));
  return norm(draftsToInput(drafts)) !== norm(draftsToInput(draftsFrom(original)));
}

/** A readable problem with one row, or null when it looks fine. */
export function draftProblem(d: FitmentDraft, earliest: number, latest: number): string | null {
  if (!d.brand) return "Pilih merek.";
  for (const [label, value] of [["Tahun dari", d.year_from], ["Tahun sampai", d.year_to]] as const) {
    const v = value.trim();
    if (v === "") continue;
    if (!/^\d{4}$/.test(v)) return `${label} harus 4 angka, mis. 2015.`;
    const n = Number(v);
    if (n < earliest || n > latest) return `${label} harus antara ${earliest} dan ${latest}.`;
  }
  const from = toYear(d.year_from);
  const to = toYear(d.year_to);
  if (from !== null && to !== null && from > to) return "Tahun dari tidak boleh setelah tahun sampai.";
  return null;
}

export function yearRangeText(from: number | null, to: number | null): string {
  if (from && to) return from === to ? String(from) : `${from}–${to}`;
  if (from) return `${from}–`;
  if (to) return `–${to}`;
  return "";
}

/** Same wording as the backend's fitment_label(): "Toyota Avanza", "Toyota (semua model)". */
export function fitmentName(brandLabel: string, model: string): string {
  return model ? `${brandLabel} ${model}` : `${brandLabel} (semua model)`;
}
