// =============================================================================
// === frontend/lib/customerDirectory.ts ===
// =============================================================================
// 12 Dec 2026 — Pelanggan & Kendaraan (one page). The search, the filter
// chips and the status chips, as plain functions over the one list
// GET /api/customers/directory/ returns, so they are easy to test and the
// page stays thin. The Harus Servis / STNK flags themselves come from the
// backend (Vehicle's own properties); this file only reads them.
import type { DirectoryCustomer, DirectoryVehicle, VehicleCatalog } from "@/lib/api/service";

export type DirectoryFilter = "all" | "due" | "stnk" | "institutional";

/** A customer with more cars than this shows the first few, then "Tampilkan N lagi". */
export const FOLD_AFTER = 3;

function words(s: string | null | undefined): string {
  return (s ?? "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
}

/** Letters and digits only: "BP 2344 AS" -> "bp2344as", "0812-77" -> "081277". */
function compact(s: string | null | undefined): string {
  return (s ?? "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

export function customerMatches(c: DirectoryCustomer, query: string): boolean {
  const q = words(query);
  if (!q) return true;
  if (words(c.name).includes(q) || words(c.stnk_name).includes(q) || words(c.email).includes(q)) return true;
  const digits = query.replace(/\D/g, "");
  return digits.length >= 3 && c.phone.replace(/\D/g, "").includes(digits);
}

export function vehicleMatches(v: DirectoryVehicle, query: string): boolean {
  const q = words(query);
  if (!q) return true;
  const qc = compact(query);
  return (qc.length > 0 && compact(v.plate_number).includes(qc)) || words(v.model).includes(q);
}

export interface DirectoryRow {
  customer: DirectoryCustomer;
  /** The cars to show under the customer, in plate order. */
  vehicles: DirectoryVehicle[];
  /** True when only some cars match (search or a car filter is on): never folded. */
  narrowed: boolean;
}

/**
 * The rows to show. Search finds a customer by name / STNK name / email /
 * phone (then all their cars show) or by a car's plate or model (then only
 * the matching cars show). Harus Servis and STNK Segera Habis keep only the
 * customers that have such a car, with only those cars. Institusi/Tender
 * keeps institutional customers.
 */
export function filterDirectory(
  customers: DirectoryCustomer[], filter: DirectoryFilter, query: string,
): DirectoryRow[] {
  const rows: DirectoryRow[] = [];
  for (const customer of customers) {
    if (filter === "institutional" && customer.customer_type !== "INSTITUTIONAL") continue;
    let vehicles = customer.vehicles;
    let narrowed = false;
    if (filter === "due" || filter === "stnk") {
      vehicles = vehicles.filter((v) => (filter === "due" ? v.is_due_for_service : v.is_registration_expiring_soon));
      if (vehicles.length === 0) continue;
      narrowed = true;
    }
    if (words(query) && !customerMatches(customer, query)) {
      vehicles = vehicles.filter((v) => vehicleMatches(v, query));
      if (vehicles.length === 0) continue;
      narrowed = true;
    }
    rows.push({ customer, vehicles, narrowed });
  }
  return rows;
}

export function filterCounts(customers: DirectoryCustomer[]): { due: number; stnk: number; institutional: number } {
  let due = 0, stnk = 0, institutional = 0;
  for (const c of customers) {
    if (c.customer_type === "INSTITUTIONAL") institutional += 1;
    for (const v of c.vehicles) {
      if (v.is_due_for_service) due += 1;
      if (v.is_registration_expiring_soon) stnk += 1;
    }
  }
  return { due, stnk, institutional };
}

/** Whole days from today to `dateISO` ("YYYY-MM-DD"), both as calendar days. */
export function daysUntil(dateISO: string, todayISO: string): number {
  const toUTC = (iso: string) => {
    const [y, m, d] = iso.split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  };
  return Math.round((toUTC(dateISO) - toUTC(todayISO)) / 86_400_000);
}

export type VehicleStatusKind = "stnk" | "due" | "ok";
export interface VehicleStatus { kind: VehicleStatusKind; label: string }

/** The status chips for one car: STNK first, then Harus Servis, else AMAN. */
export function vehicleStatuses(v: DirectoryVehicle, todayISO: string): VehicleStatus[] {
  const out: VehicleStatus[] = [];
  if (v.is_registration_expiring_soon && v.registration_expiry) {
    const d = daysUntil(v.registration_expiry, todayISO);
    out.push({ kind: "stnk", label: d < 0 ? "STNK LEWAT" : d === 0 ? "STNK HARI INI" : `STNK ${d} HARI` });
  }
  if (v.is_due_for_service) out.push({ kind: "due", label: "HARUS SERVIS" });
  return out.length > 0 ? out : [{ kind: "ok", label: "AMAN" }];
}

/**
 * Best guess of Merek + Model from an old free-text value ("Toyota corolla",
 * "mitsubishi xpander"), used to pre-fill the form when such a vehicle is
 * first edited. Only a sure match is returned: the brand must start the
 * text as a whole word, the model must then match one listed model exactly
 * (ignoring case and spaces); otherwise model_name is "" and the person
 * picks it. A brand that does not start the text is never guessed.
 */
export function guessBrandModel(text: string, catalog: VehicleCatalog | null): { brand: string; model_name: string } {
  const t = words(text);
  if (!catalog || !t) return { brand: "", model_name: "" };
  for (const b of catalog.brands) {
    const label = words(b.label);
    if (t === label || t.startsWith(`${label} `)) {
      const rest = t.slice(label.length).trim();
      const model = b.models.find((m) => words(m) === rest);
      return { brand: b.code, model_name: model ?? "" };
    }
  }
  return { brand: "", model_name: "" };
}

/** Today's local calendar date (never toISOString(), which is UTC). */
export function todayISO(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
