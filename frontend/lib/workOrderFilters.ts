// 26 Dec 2026 — the Work Order list's filters (Pak Made): mekanik, tanggal,
// status pembayaran, merek/model. They live in the URL, so Back from a WO
// returns to the same list; the backend does the filtering
// (apps/workorders/list_filters.py).
import type { WorkOrderListParams } from "@/lib/api/workorders";
import { todayISO } from "@/lib/format";

export type DatePreset = "" | "hari-ini" | "7-hari" | "bulan-ini" | "bulan-lalu" | "pilih";

export interface WorkOrderFilters {
  mekanik: string;   // mechanic id, "none" = no mechanic yet
  bayar:   string;   // a PAYMENT_OPTIONS value
  tanggal: DatePreset;
  dari:    string;   // only with tanggal = "pilih"
  sampai:  string;
  merek:   string;
  model:   string;
}

export const NO_FILTERS: WorkOrderFilters = {
  mekanik: "", bayar: "", tanggal: "", dari: "", sampai: "", merek: "", model: "",
};

// Same words as the "Status Pembayaran" pill; Belum Lunas = Belum Dibayar + Sebagian.
export const PAYMENT_OPTIONS = [
  { value: "UNBILLED",       label: "Belum Ditagih" },
  { value: "UNPAID",         label: "Belum Lunas" },
  { value: "ISSUED",         label: "Belum Dibayar" },
  { value: "PARTIALLY_PAID", label: "Dibayar Sebagian" },
  { value: "PAID",           label: "Lunas" },
  { value: "CANCELLED",      label: "Invoice Dibatalkan" },
];

export const DATE_OPTIONS: { value: DatePreset; label: string }[] = [
  { value: "hari-ini",   label: "Hari ini" },
  { value: "7-hari",     label: "7 hari terakhir" },
  { value: "bulan-ini",  label: "Bulan ini" },
  { value: "bulan-lalu", label: "Bulan lalu" },
  { value: "pilih",      label: "Pilih tanggal…" },
];

const KEYS = Object.keys(NO_FILTERS) as (keyof WorkOrderFilters)[];

export function filtersFromParams(params: { get(name: string): string | null }): WorkOrderFilters {
  const read = Object.fromEntries(KEYS.map((key) => [key, params.get(key) ?? ""])) as unknown as WorkOrderFilters;
  // A hand-edited or old link: ignore what the page doesn't know.
  if (!DATE_OPTIONS.some((o) => o.value === read.tanggal)) read.tanggal = "";
  if (!PAYMENT_OPTIONS.some((o) => o.value === read.bayar)) read.bayar = "";
  if (read.tanggal !== "pilih") { read.dari = ""; read.sampai = ""; }
  if (!read.merek) read.model = "";
  return read;
}

export function writeFilters(params: URLSearchParams, filters: WorkOrderFilters): void {
  for (const key of KEYS) {
    if (filters[key]) params.set(key, filters[key]); else params.delete(key);
  }
}

/** How many of the dropdowns are in use. */
export function activeFilterCount(f: WorkOrderFilters): number {
  return [f.mekanik, f.bayar, f.tanggal, f.merek, f.model].filter(Boolean).length;
}

/** An ISO day built from its parts, never through UTC. Day 0 = last day of the month before. */
function iso(year: number, month: number, day: number): string {
  const d = new Date(year, month - 1, day);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function dateRange(f: WorkOrderFilters, today: string = todayISO()): { from?: string; to?: string } {
  const [y, m, d] = today.split("-").map(Number);
  switch (f.tanggal) {
    case "hari-ini":   return { from: today, to: today };
    case "7-hari":     return { from: iso(y, m, d - 6), to: today };
    case "bulan-ini":  return { from: iso(y, m, 1), to: today };
    case "bulan-lalu": return { from: iso(y, m - 1, 1), to: iso(y, m, 0) };
    case "pilih": {
      // Picked the wrong way round: still the same days.
      const [from, to] = f.dari && f.sampai && f.dari > f.sampai ? [f.sampai, f.dari] : [f.dari, f.sampai];
      return { from: from || undefined, to: to || undefined };
    }
    default:           return {};
  }
}

export function filterParams(f: WorkOrderFilters): Omit<WorkOrderListParams, "status" | "search"> {
  const { from, to } = dateRange(f);
  return {
    mechanic: f.mekanik || undefined, payment: f.bayar || undefined,
    date_from: from, date_to: to,
    brand: f.merek || undefined, model: f.model || undefined,
  };
}
