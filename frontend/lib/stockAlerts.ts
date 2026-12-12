// =============================================================================
// === frontend/lib/stockAlerts.ts ===
// =============================================================================
// 12 Dec 2026 — "Stok Perlu Diisi". Labels, colours and small helpers for
// stock-alert tiers, shared by the part form, the parts list, the Ringkasan
// card and Pengaturan -> Peringatan Stok.
//
// The rule itself is NOT here. The backend works out each part's
// alert_threshold (apps/inventory/stock_alerts.py); stockAlertState() only
// compares the part's current stock with it, so a stock change made on this
// page shows straight away without copying the rule.
import type { Part, StockAlertLevel } from "@/lib/api/service";

export const STOCK_ALERT_LEVELS: StockAlertLevel[] = [
  "MAHAL", "SEDANG", "CEPAT_HABIS", "CUSTOM", "NOT_STOCKED",
];

/** The three tiers whose number the shop sets in Pengaturan. */
export type StockAlertTier = "MAHAL" | "SEDANG" | "CEPAT_HABIS";
export const STOCK_ALERT_TIERS: StockAlertTier[] = ["MAHAL", "SEDANG", "CEPAT_HABIS"];

// Mirrors Part.StockAlertLevel's labels on the backend exactly.
export const STOCK_ALERT_LABELS: Record<StockAlertLevel, string> = {
  MAHAL: "Mahal",
  SEDANG: "Sedang",
  CEPAT_HABIS: "Cepat Habis",
  CUSTOM: "Atur sendiri",
  NOT_STOCKED: "Tidak distok",
};

export const STOCK_ALERT_EXAMPLES: Record<StockAlertLevel, string> = {
  MAHAL: "Alternator, dinamo starter",
  SEDANG: "Kanvas rem, master rem, wiper",
  CEPAT_HABIS: "Oli, filter oli, coolant, lampu",
  CUSTOM: "Angka khusus di tiap part",
  NOT_STOCKED: "Dibeli saat ada pekerjaan",
};

/** Chip colours per tier (CSS tokens from globals.css). */
export const STOCK_ALERT_CHIP: Record<StockAlertLevel, { background: string; color: string }> = {
  MAHAL: { background: "var(--rust-light)", color: "var(--rust-dark)" },
  SEDANG: { background: "var(--hazard-light)", color: "var(--hazard-ink)" },
  CEPAT_HABIS: { background: "var(--workshop-lt)", color: "var(--workshop)" },
  CUSTOM: { background: "var(--paper-2)", color: "var(--ink-soft)" },
  NOT_STOCKED: { background: "transparent", color: "var(--steel)" },
};

function toNumber(value: string | number | null | undefined): number {
  const n = typeof value === "number" ? value : parseFloat(value ?? "");
  return Number.isFinite(n) ? n : 0;
}

/** "4.00" -> "4", "2.50" -> "2,5", "1500.00" -> "1.500" (Indonesian grouping). */
export function formatQty(value: string | number | null | undefined): string {
  return toNumber(value).toLocaleString("id-ID", { maximumFractionDigits: 2 });
}

/** "out" = at or below zero, "low" = above zero but at/below its threshold. */
export type StockAlertState = "out" | "low" | null;

export function stockAlertState(part: Pick<Part, "current_stock" | "alert_threshold">): StockAlertState {
  if (part.alert_threshold === null || part.alert_threshold === undefined) return null;
  const stock = toNumber(part.current_stock);
  if (stock <= 0) return "out";
  return stock <= toNumber(part.alert_threshold) ? "low" : null;
}

/** "saat habis" for a 0 threshold, "≤ 2" otherwise, "—" when it never alerts. */
export function thresholdLabel(threshold: string | null | undefined): string {
  if (threshold === null || threshold === undefined) return "—";
  const n = toNumber(threshold);
  return n <= 0 ? "saat habis" : `≤ ${formatQty(n)}`;
}
