// =============================================================================
// === frontend/lib/vehicleForm.ts ===
// =============================================================================
// 12 Dec 2026 — the vehicle part of Tambah Pelanggan and "+ Kendaraan":
// what the form holds while typing (strings), its checks, and the payload.
// The backend checks everything again (apps/service VehicleSerializer);
// these only catch mistakes before the request.
import type { VehicleCreatePayload, VehicleEditPayload } from "@/lib/api/service";

export interface VehicleDraft {
  plate_number:        string;
  manufacture_year:    string;
  brand:               string;
  model_name:          string;
  body_style:          string;
  current_odometer_km: string;   // "45.000" is fine; only digits count
  color:               string;
  registration_expiry: string;   // "YYYY-MM-DD" from <input type="date">, or ""
  chassis_number:      string;
  engine_number:       string;
  bpkb_number:         string;
}

export const EARLIEST_VEHICLE_YEAR = 1950;

export function emptyVehicleDraft(): VehicleDraft {
  return {
    plate_number: "", manufacture_year: "", brand: "", model_name: "", body_style: "",
    current_odometer_km: "", color: "", registration_expiry: "",
    chassis_number: "", engine_number: "", bpkb_number: "",
  };
}

export type VehicleDraftField = keyof VehicleDraft;

/** Field -> problem; empty when the draft can be sent. */
export function vehicleDraftProblems(d: VehicleDraft, latestYear: number): Partial<Record<VehicleDraftField, string>> {
  const out: Partial<Record<VehicleDraftField, string>> = {};
  if (!d.plate_number.trim()) out.plate_number = "Isi nomor plat.";
  const year = d.manufacture_year.trim();
  if (!/^\d{4}$/.test(year)) out.manufacture_year = "Tahun 4 angka, mis. 2018.";
  else if (Number(year) < EARLIEST_VEHICLE_YEAR || Number(year) > latestYear)
    out.manufacture_year = `Tahun antara ${EARLIEST_VEHICLE_YEAR} dan ${latestYear}.`;
  if (!d.brand) out.brand = "Pilih merek.";
  if (!d.model_name) out.model_name = "Pilih model.";
  if (d.current_odometer_km.trim() && !/^[\d.\s]+$/.test(d.current_odometer_km.trim()))
    out.current_odometer_km = "KM hanya angka.";
  return out;
}

/** Plate as the backend stores it: "bp  2344 as " -> "BP 2344 AS". */
export function tidyPlate(s: string): string {
  return s.split(/\s+/).filter(Boolean).join(" ").toUpperCase();
}

export function draftToPayload(d: VehicleDraft): Omit<VehicleCreatePayload, "customer"> {
  const payload: Omit<VehicleCreatePayload, "customer"> = {
    plate_number: tidyPlate(d.plate_number),
    manufacture_year: Number(d.manufacture_year.trim()),
    brand: d.brand,
    model_name: d.model_name,
    vehicle_type: "Mobil",
  };
  const km = d.current_odometer_km.replace(/\D/g, "");
  if (km) payload.current_odometer_km = Number(km);
  // Optional text fields only when filled (an empty date would be refused).
  if (d.body_style) payload.body_style = d.body_style;
  if (d.color.trim()) payload.color = d.color.trim();
  if (d.registration_expiry) payload.registration_expiry = d.registration_expiry;
  if (d.chassis_number.trim()) payload.chassis_number = d.chassis_number.trim().toUpperCase();
  if (d.engine_number.trim()) payload.engine_number = d.engine_number.trim().toUpperCase();
  if (d.bpkb_number.trim()) payload.bpkb_number = d.bpkb_number.trim().toUpperCase();
  return payload;
}

/**
 * What Edit Data Kendaraan sends. A date box left empty (or cleared) holds
 * "", which the backend refuses as a wrong date format; null means "no date".
 */
export function vehicleEditPayload(form: VehicleEditPayload): VehicleEditPayload {
  return { ...form, registration_expiry: form.registration_expiry || null };
}

const EDIT_LABELS: Record<string, string> = {
  plate_number: "Nomor Plat", manufacture_year: "Tahun Pembuatan", brand: "Merek", model_name: "Model",
  body_style: "Jenis Bodi", color: "Warna", chassis_number: "No. Rangka", engine_number: "No. Mesin",
  bpkb_number: "No. BPKB", registration_expiry: "STNK Berlaku Sampai", current_odometer_km: "KM Saat Ini",
};

/** Backend field errors, each naming its field unless the message already does. */
export function vehicleEditErrors(errors: unknown): string[] {
  if (!errors || typeof errors !== "object") return [];
  return Object.entries(errors as Record<string, unknown>).flatMap(([field, value]) =>
    apiFieldErrors({ [field]: value }).map((message) => {
      const label = EDIT_LABELS[field];
      return label && !message.toLowerCase().includes(label.toLowerCase()) ? `${label}: ${message}` : message;
    }));
}

/** Backend field errors ({plate_number: ["..."]}) as one readable line each. */
export function apiFieldErrors(errors: unknown): string[] {
  if (!errors || typeof errors !== "object") return [];
  const out: string[] = [];
  for (const value of Object.values(errors as Record<string, unknown>)) {
    if (Array.isArray(value)) out.push(...value.map(String));
    else if (typeof value === "string") out.push(value);
  }
  return out;
}
