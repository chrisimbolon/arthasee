// =============================================================================
// === frontend/lib/mechanicDashboard.ts ===
// =============================================================================
// 13 Dec 2026 — the small bits of arithmetic and wording behind the
// mechanic dashboard (/mekanik), kept out of the page so they can be
// tested on their own. No React, no fetching.

export const MONTH_NAMES_ID = [
  "Januari", "Februari", "Maret", "April", "Mei", "Juni",
  "Juli", "Agustus", "September", "Oktober", "November", "Desember",
];

export function toNumber(value: number | string | null | undefined): number {
  const n = typeof value === "number" ? value : parseFloat(value ?? "");
  return Number.isFinite(n) ? n : 0;
}

export function formatRupiah(value: number | string): string {
  return new Intl.NumberFormat("id-ID", {
    style: "currency", currency: "IDR", maximumFractionDigits: 0,
  }).format(toNumber(value)).replace(/\s/g, "");
}

export interface TargetInput {
  year: number;
  month: number;
  days_left: number;
  monthly_target: number | string;
  labor_revenue: number | string;
  percent_of_target: number | string;
}

export interface TargetSummary {
  title: string;          // "Target Desember 2026"
  daysLeftLabel: string;  // "18 hari lagi" / "Hari terakhir"
  percent: number;        // whole number (rounded like the owner page), may exceed 100
  barWidth: number;       // 0..100
  met: boolean;
  remaining: number;      // 0 once met
}

export function summarizeTarget(t: TargetInput): TargetSummary {
  const target = toNumber(t.monthly_target);
  const revenue = toNumber(t.labor_revenue);
  // Same rounding and the same "met" rule as the owner's Mekanik page
  // (toFixed(0) there, >= 100%), so both screens always agree.
  const realPercent = toNumber(t.percent_of_target);
  const percent = Number(realPercent.toFixed(0));
  const met = realPercent >= 100;
  return {
    title: `Target ${MONTH_NAMES_ID[t.month - 1] ?? ""} ${t.year}`.trim(),
    daysLeftLabel: t.days_left <= 0 ? "Hari terakhir" : `${t.days_left} hari lagi`,
    percent,
    barWidth: Math.max(0, Math.min(100, realPercent)),
    met,
    remaining: Math.max(0, target - revenue),
  };
}

/** Badge colours per WO status (same palette as the rest of the app). */
export function statusTone(status: string): { bg: string; ink: string } {
  switch (status) {
    case "IN_PROGRESS": return { bg: "var(--hazard-light)", ink: "var(--hazard-ink)" };
    case "QC":          return { bg: "var(--workshop-lt)", ink: "var(--workshop)" };
    default:            return { bg: "var(--paper-2)", ink: "var(--ink-soft)" };
  }
}

/** "Penanggung jawab" and/or "Tahap: Bodi, Cat". */
export function jobRoleLabel(isResponsible: boolean, myStages: string[]): string {
  const parts: string[] = [];
  if (isResponsible) parts.push("Penanggung jawab");
  if (myStages.length) parts.push(`Tahap: ${myStages.join(", ")}`);
  return parts.join(" · ");
}

function hhmm(d: Date): string {
  return `${String(d.getHours()).padStart(2, "0")}.${String(d.getMinutes()).padStart(2, "0")}`;
}

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

/** Owner's Mekanik page: "hari ini, 10.12" / "kemarin, 08.03" / "3 Des 2026". */
export function lastSeenLabel(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "Belum pernah masuk";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Belum pernah masuk";
  if (sameDay(d, now)) return `Terakhir masuk hari ini, ${hhmm(d)}`;
  const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1);
  if (sameDay(d, yesterday)) return `Terakhir masuk kemarin, ${hhmm(d)}`;
  const month = MONTH_NAMES_ID[d.getMonth()].slice(0, 3);
  return `Terakhir masuk ${d.getDate()} ${month} ${d.getFullYear()}`;
}

/** "Terkunci sampai 10.27" for a login locked after 5 wrong PINs. */
export function lockedLabel(iso: string | null | undefined): string {
  if (!iso) return "Terkunci";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "Terkunci" : `Terkunci sampai ${hhmm(d)} (5× PIN salah)`;
}
