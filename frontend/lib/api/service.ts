// ===========================================================
// === frontend/lib/api/service.ts ===
// ===========================================================
import api from "@/lib/api";

export type CustomerType = "INDIVIDUAL" | "INSTITUTIONAL";

export interface Customer {
  id:            string;
  name:          string;
  phone:         string;
  // 12 Dec 2026 — now on the API (Tambah Pelanggan asks for it).
  email:         string;
  stnk_name:     string;
  // Distinguishes institutional/tender clients (government bodies,
  // police, large companies) from regular walk-in customers — added
  // once apps.contracts needed a real way to filter which customers
  // are eligible to have a Contract attached, rather than showing
  // every customer in that picker, undifferentiated, forever.
  customer_type: CustomerType;
  // 27 Dec 2026 — Golongan Harga; null = Reguler.
  price_group:      string | null;
  price_group_name: string | null;
  vehicle_count: number;
  created_at:    string;
  updated_at:    string;
}

export interface PartUsageSummary {
  id:                 string;
  part:               string;
  part_name:          string;
  quantity:           string;
  unit:               string;
  unit_price_at_time: string;
}

export interface ServiceRecord {
  id:                string;
  vehicle:           string;
  service_date:      string;
  odometer_km:       number;
  issue_description: string;
  parts_replaced:    string;
  notes:             string;
  part_usages:       PartUsageSummary[];
  // Set once an Invoice exists for this record (OneToOneField on the
  // backend) — null until then. Drives whether the UI shows "Buat
  // Invoice" or "Lihat Invoice" per record.
  invoice_id:        string | null;
  // The actual, final invoice amount — null until an Invoice exists,
  // "0" if one exists but has no line items yet. Distinct from
  // original_estimate_total (what was quoted before work started) —
  // this is what was actually charged. Drives the cost shown per
  // entry on the Vehicle Timeline.
  invoice_total:     string | null;
  // Set when this record traces back through a WorkOrder to an
  // approved Estimate — null for plain records or ones that never
  // went through the estimate flow. Purely a reference point at
  // invoice-creation time, never enforced against the real invoice.
  original_estimate_total: string | null;
  estimate_id:     string | null;
  estimate_number: string | null;  
  work_order_id:     string | null;
  work_order_number: string | null;
  created_by:        string | null;
  created_by_name:   string | null;
  created_at:        string;
}

export interface Vehicle {
  id:                       string;
  customer:                 string;
  customer_name:            string;
  plate_number:             string;
  manufacture_year:         number;
  vehicle_type:             string;
  body_style:               string;
  // 12 Dec 2026 — the DISPLAY name ("Toyota Avanza"), built by the backend
  // from brand + model_name; read-only. A vehicle saved before Merek/Model
  // existed has brand "" and keeps the text it was typed with.
  model:                    string;
  brand:                    string;   // vehicle-list code, e.g. "TOYOTA"; "" = not picked yet
  brand_label:              string;   // "Toyota"; "" when brand is ""
  model_name:               string;   // "Avanza"
  chassis_number:           string;
  engine_number:            string;
  bpkb_number:              string;
  color:                    string;
  registration_expiry:      string | null;
  current_odometer_km:      number;
  last_service_date:        string | null;
  last_service_odometer_km: number | null;
  is_due_for_service:       boolean;
  is_registration_expiring_soon: boolean;
  service_records?:         ServiceRecord[];
  created_at:               string;
  updated_at:               string;
}

// ── Sprint 7, Task 7.1: Part taxonomy ──────────────────────────
// Every value here matches the backend's models.TextChoices exactly
// (apps/inventory/models.py) — the empty string "" is a real,
// distinct state (blank/unset), not a placeholder to work around;
// it's the honest migration-backfill state for every part that
// existed before this taxonomy shipped (Busi, Filter).
export type ItemType = "SPARE_PART" | "FLUID";
export type VehicleBrand = "TOYOTA" | "HONDA" | "DAIHATSU" | "SUZUKI" | "MITSUBISHI" | "";
export type FluidBrand = "SHELL" | "CASTROL" | "REPSOL" | "FASTRON" | "PERTAMINA_MEDITRAN" | "";
export type ViscosityGrade = "10W-40" | "5W-30" | "SAE_90" | "SAE_140" | "";
export type ReorderCadence = "HARIAN" | "MINGGUAN" | "BULANAN" | "TIGA_BULANAN" | "";
// 12 Dec 2026 — "Stok Perlu Diisi" tier (Part.StockAlertLevel on the backend).
// Labels and colours: lib/stockAlerts.ts.
export type StockAlertLevel = "MAHAL" | "SEDANG" | "CEPAT_HABIS" | "CUSTOM" | "NOT_STOCKED";

// 12 Dec 2026 — "Cocok untuk kendaraan" (part fitment). One row as the API
// shows it (apps/inventory/fitment.py, effective_fitments). model "" = every
// model of the brand; a null year = open-ended. legacy=true (id null) is the
// old single Merk Kendaraan standing in until the part's fitment is saved.
export interface PartFitment {
  id:          string | null;
  brand:       string;
  brand_label: string;
  model:       string;
  year_from:   number | null;
  year_to:     number | null;
  label:       string;   // "Toyota Avanza 2012–2021"
  legacy:      boolean;
}

// What PUT /api/parts/<id>/fitments/ takes: the part's complete new list.
export interface PartFitmentInput {
  brand:     string;
  model:     string;
  year_from: number | null;
  year_to:   number | null;
}

// GET /api/vehicle-catalog/ — shared brands/models plus this shop's own.
export interface VehicleCatalogBrand {
  code:        string;
  label:       string;
  models:      string[];
  shop_models: string[];
}
export interface VehicleCatalog {
  brands:        VehicleCatalogBrand[];
  earliest_year: number;
  latest_year:   number;
}

export interface Part {
  id:            string;
  name:          string;
  sku:           string;
  unit:          string;
  current_stock: string;
  unit_price:    string;
  // Real ledger-consistency fix, 24 Aug 2026 — "Last Cost," updated
  // automatically every time this part is actually received via a
  // real GRN (see the backend's own GoodsReceivedNoteLineItem.save()
  // docstring). Read-only — system-derived only, never hand-typed;
  // see PartSerializer's own read_only_fields for why. "0" is a real,
  // honest state meaning "this part has never actually gone through
  // a real GRN yet," not a guessed/zero cost — WorkOrderMaterialLine
  // itself falls back to unit_price for exactly this case.
  cost_price:    string;
  // The part's own threshold, used only when stock_alert_level is
  // "CUSTOM" (Atur sendiri). "0" = alert only when stock runs out.
  // 12 Dec 2026: the old "HARIAN never alerts" exception is retired.
  minimum_stock: string;
  // 12 Dec 2026 — when this part shows under "Stok Perlu Diisi".
  stock_alert_level: StockAlertLevel;
  // Read-only, worked out by the backend (apps/inventory/stock_alerts.py):
  // the stock level at or below which this part alerts ("2.00"), or null
  // when it never does (Tidak distok). See stockAlertState().
  alert_threshold: string | null;
  // Sprint 7, Task 7.1 — see the type comment above each type alias.
  item_type:       ItemType;
  vehicle_brand:   VehicleBrand;
  fluid_brand:     FluidBrand;
  viscosity_grade: ViscosityGrade;
  reorder_cadence: ReorderCadence;
  // 12 Dec 2026 — what this part fits, read-only; written via
  // partsApi.setFitments(). Always [] for a Fluida.
  fitments: PartFitment[];
  // 27 Dec 2026 — price group id -> this part's own price for it. A group that
  // isn't here follows unit_price (Reguler). Written via setGroupPrices().
  group_prices: Record<string, string>;
  created_at:    string;
  updated_at:    string;
}

export interface PartUsage {
  id:                 string;
  service_record:     string;
  part:                string;
  part_name:          string;
  unit:               string;
  quantity:           string;
  unit_price_at_time: string;
  resulting_stock:    string;
  created_at:         string;
}

export interface StockAdjustment {
  id:               string;
  part:             string;
  part_name:        string;
  quantity_change:  string;
  reason:           "restock" | "correction" | "damage";
  notes:            string;
  created_by:       string | null;
  created_by_name:  string | null;
  resulting_stock:  string;
  created_at:       string;
}

export interface StockSummary {
  total_parts:              number;
  total_stock_value:        string;
  // Deliberately a string, not a boolean flag — states plainly which
  // valuation basis this figure uses. As of 24 Aug 2026, this is
  // cost_price (matching Account 1301's own real GL basis on both
  // sides), with an honest caveat about parts still at cost_price=0
  // falling back to unit_price until their first real GRN.
  total_stock_value_basis:  string;
  out_of_stock_count:       number;
  low_stock_count:          number;
  // 12 Dec 2026 — parts per stock-alert tier (every tier present).
  alert_level_counts:       Record<StockAlertLevel, number>;
}

// 12 Dec 2026 — GET /api/parts/restock-alerts/, the Ringkasan card.
export interface RestockAlerts {
  count:              number;
  out_of_stock_count: number;
  thresholds:         { mahal: string; sedang: string; cepat_habis: string };
  // Most urgent first: out of stock, then Mahal, Sedang, Cepat Habis,
  // Atur sendiri, then by name.
  results:            Part[];
}

export interface StockMovement {
  type:               "usage" | "adjustment";
  date:                string;
  quantity_change:     string;
  reason:              string;
  service_record_id:   string | null;
  notes:               string;
  // 26 Aug 2026 — real per-purchase price, when it's actually known
  // (a GRN or Quick Purchase origin). null for a manual "Sesuaikan
  // Stok" restock (no price was ever entered for it) or any non-
  // restock movement — an honest gap, not a guessed number. See the
  // backend's own movement_history() docstring for the full story.
  unit_cost?:          string | number | null;
  created_by_name?:    string | null;
}

export interface ApiErrorShape {
  success: false;
  errors?:  Record<string, string[]>;
  message?: string;
}

// ── Sprint 7, Task 7.3: Stock Opname ───────────────────────────
// Mirrors apps/inventory/serializers.py's StockOpnameSessionSerializer
// / StockOpnameLineItemSerializer exactly. Note: unit_price is
// deliberately NOT part of this shape (the backend serializer never
// exposes it here) — the frontend cross-references Part.unit_price
// from the already-fetched parts list to compute Rupiah preview
// totals client-side, rather than duplicating pricing data onto
// every line item response.

export interface StockOpnameLineItem {
  id:                    string;
  part:                  string;
  part_name:             string;
  unit:                  string;
  system_stock_at_time:  string;
  physical_count:        string | null;
  variance:              string | null;
}

export interface StockOpnameSession {
  id:               string;
  number:           string;
  status:           "DRAFT" | "COMPLETED";
  completed_at:     string | null;
  created_by:       string | null;
  created_by_name:  string | null;
  line_items:       StockOpnameLineItem[];
  created_at:       string;
  updated_at:       string;
}

// 12 Dec 2026 — GET /api/customers/directory/ (Pelanggan & Kendaraan).
export interface DirectoryVehicle {
  id:                  string;
  plate_number:        string;
  brand:               string;
  brand_label:         string;
  model_name:          string;
  model:               string;   // display name; old free text when brand is ""
  manufacture_year:    number;
  body_style:          string;
  current_odometer_km: number;
  last_service_date:   string | null;
  registration_expiry: string | null;
  is_due_for_service:  boolean;
  is_registration_expiring_soon: boolean;
}
export interface DirectoryCustomer {
  id:            string;
  name:          string;
  phone:         string;
  email:         string;
  stnk_name:     string;
  customer_type: CustomerType;
  vehicles:      DirectoryVehicle[];   // by plate
}

export const customersApi = {
  async list(opts?: { search?: string; customerType?: CustomerType }): Promise<Customer[]> {
    const params: Record<string, string> = {};
    if (opts?.search) params.search = opts.search;
    if (opts?.customerType) params.customer_type = opts.customerType;
    const { data } = await api.get("/api/customers/", { params });
    return data.results;
  },
  async create(payload: { name: string; phone?: string; email?: string; stnk_name?: string; customer_type?: CustomerType }): Promise<Customer> {
    const { data } = await api.post("/api/customers/", payload);
    return data.customer;
  },
  // 12 Dec 2026 — Pelanggan & Kendaraan: every customer with every car.
  async directory(): Promise<DirectoryCustomer[]> {
    const { data } = await api.get("/api/customers/directory/");
    return data.customers;
  },
  // 12 Dec 2026 — Tambah Pelanggan: the customer and their first car
  // together, or not at all (vehicle null = customer only). A 400 carries
  // errors.customer or errors.vehicle (field -> messages).
  async createWithVehicle(payload: {
    customer: {
      name: string; phone?: string; email?: string; stnk_name?: string; customer_type?: CustomerType;
      price_group?: string | null;
    };
    vehicle: Omit<VehicleCreatePayload, "customer"> | null;
  }): Promise<{ customer: Customer; vehicle: Vehicle | null }> {
    const { data } = await api.post("/api/customers/with-vehicle/", payload);
    return { customer: data.customer, vehicle: data.vehicle };
  },
  async update(id: string, payload: Partial<{ name: string; phone: string; email: string; stnk_name: string; customer_type: CustomerType; price_group: string | null }>): Promise<Customer> {
    const { data } = await api.put(`/api/customers/${id}/`, payload);
    return data.customer;
  },
  async remove(id: string): Promise<void> {
    await api.delete(`/api/customers/${id}/`);
  },

  // 13 Sep 2026 — real, single-customer fetch. customer-detail's own
  // page needs this directly (list() only ever returns the whole
  // org's customers, no by-id lookup existed before this).
  async get(id: string): Promise<Customer> {
    const { data } = await api.get(`/api/customers/${id}/`);
    return data.customer;
  },
  // 13 Sep 2026 — real, read-only field-change history. Mirrors the
  // backend's own CustomerFieldChangeSerializer shape exactly
  // (apps/service/serializers.py).
  async history(id: string): Promise<CustomerFieldChange[]> {
    const { data } = await api.get(`/api/customers/${id}/history/`);
    return data.changes;
  },  
};

export interface CustomerFieldChange {
  id:               string;
  field_name:       string;
  field_label:      string;
  old_value:        string;
  new_value:        string;
  changed_by_name:  string | null;
  changed_at:       string;
}

// 12 Dec 2026 — Merek + Model from the vehicle list (brand, model_name);
// the backend builds the display `model` and refuses free text.
// vehicle_type defaults to "Mobil" on the backend.
export interface VehicleCreatePayload {
  customer: string; plate_number: string; manufacture_year: number;
  brand: string; model_name: string; vehicle_type?: string; current_odometer_km?: number;
  body_style?: string; chassis_number?: string; engine_number?: string;
  bpkb_number?: string; color?: string; registration_expiry?: string;
}

export const vehiclesApi = {
  async list(opts?: { dueForService?: boolean; registrationExpiringSoon?: boolean }): Promise<Vehicle[]> {
    const params: Record<string, string> = {};
    if (opts?.dueForService) params.due_for_service = "true";
    if (opts?.registrationExpiringSoon) params.registration_expiring_soon = "true";
    const { data } = await api.get("/api/vehicles/", { params });
    return data.results;
  },
  async get(id: string): Promise<Vehicle> {
    const { data } = await api.get(`/api/vehicles/${id}/`);
    return data.vehicle;
  },
  async create(payload: VehicleCreatePayload): Promise<Vehicle> {
    const { data } = await api.post("/api/vehicles/", payload);
    return data.vehicle;
  },
  async update(id: string, payload: VehicleEditPayload): Promise<Vehicle> {
    const { data } = await api.put(`/api/vehicles/${id}/`, payload);
    return data.vehicle;
  },
  async remove(id: string): Promise<void> {
    await api.delete(`/api/vehicles/${id}/`);
  },
// 14 Sep 2026 — real, read-only field-change history. Mirrors the
  // backend's own VehicleFieldChangeSerializer shape exactly
  // (apps/service/serializers.py).
  async history(id: string): Promise<VehicleFieldChange[]> {
    const { data } = await api.get(`/api/vehicles/${id}/history/`);
    return data.changes;
  },
};

export interface VehicleFieldChange {
  id:               string;
  field_name:       string;
  field_label:      string;
  old_value:        string;
  new_value:        string;
  changed_by_name:  string | null;
  changed_at:       string;
}

// 14 Sep 2026 — real, DELIBERATELY narrower than
// Partial<VehicleCreatePayload> — that type still includes
// `customer` (required on the base VehicleCreatePayload, so still
// technically assignable through Partial<...>). Vehicle ownership
// reassignment is explicitly excluded from the edit flow (backend:
// VehicleDetailView.put() rejects a `customer` key outright) — this
// type enforces the same exclusion on the frontend at compile time,
// not just by convention in the form's own JSX.
export interface VehicleEditPayload {
  plate_number?:        string;
  vehicle_type?:         string;
  // 12 Dec 2026 — send both, or neither (an edit that leaves Merek/Model
  // alone keeps an old free-text vehicle as it is).
  brand?:                string;
  model_name?:           string;
  manufacture_year?:     number;
  body_style?:           string;
  color?:                string;
  chassis_number?:       string;
  engine_number?:        string;
  bpkb_number?:          string;
  registration_expiry?:  string | null;   // null = no date; "" is refused
  current_odometer_km?:  number;
}

export const serviceRecordsApi = {
  async list(vehicleId: string): Promise<ServiceRecord[]> {
    const { data } = await api.get(`/api/vehicles/${vehicleId}/service-records/`);
    return data.results;
  },
  async create(vehicleId: string, payload: {
    service_date: string; odometer_km: number;
    issue_description: string; parts_replaced?: string; notes?: string;
  }): Promise<ServiceRecord> {
    const { data } = await api.post(`/api/vehicles/${vehicleId}/service-records/`, payload);
    return data.service_record;
  },
};

// Sprint 7, Task 7.1 — shared payload shape for both create and
// update, all taxonomy fields optional (matches the backend's own
// blank=True fields — a part can be saved mid-categorization).
// cost_price is deliberately NOT part of this payload — read-only,
// system-derived, never sent by the client.
export interface PartTaxonomyPayload {
  item_type?:       ItemType;
  vehicle_brand?:   VehicleBrand;
  fluid_brand?:     FluidBrand;
  viscosity_grade?: ViscosityGrade;
  reorder_cadence?: ReorderCadence;
  stock_alert_level?: StockAlertLevel;
}

export const partsApi = {
  async list(opts?: { search?: string; lowStock?: boolean }): Promise<Part[]> {
    const params: Record<string, string> = {};
    if (opts?.search) params.search = opts.search;
    if (opts?.lowStock) params.low_stock = "true";
    const { data } = await api.get("/api/parts/", { params });
    return data.results;
  },
  async create(payload: { name: string; sku?: string; unit: string; unit_price: number; minimum_stock?: number } & PartTaxonomyPayload): Promise<Part> {
    const { data } = await api.post("/api/parts/", payload);
    return data.part;
  },
  async update(id: string, payload: Partial<{ name: string; sku: string; unit: string; unit_price: number; minimum_stock: number }> & PartTaxonomyPayload): Promise<Part> {
    const { data } = await api.put(`/api/parts/${id}/`, payload);
    return data.part;
  },
  async remove(id: string): Promise<void> {
    await api.delete(`/api/parts/${id}/`);
  },
  async stockSummary(): Promise<StockSummary> {
    const { data } = await api.get("/api/parts/stock-summary/");
    return data;
  },
  // 12 Dec 2026 — replaces ALL of a part's fitment rows ([] clears them).
  async setFitments(id: string, fitments: PartFitmentInput[]): Promise<Part> {
    const { data } = await api.put(`/api/parts/${id}/fitments/`, { fitments });
    return data.part;
  },
  // 27 Dec 2026 — owner only; null = follow Reguler.
  async setGroupPrices(id: string, prices: Record<string, number | null>): Promise<Part> {
    const { data } = await api.put(`/api/parts/${id}/group-prices/`, { prices });
    return data.part;
  },
  // 12 Dec 2026 — "Stok Perlu Diisi" on Ringkasan.
  async restockAlerts(): Promise<RestockAlerts> {
    const { data } = await api.get("/api/parts/restock-alerts/");
    return data;
  },
  async movements(partId: string): Promise<StockMovement[]> {
    const { data } = await api.get(`/api/parts/${partId}/movements/`);
    return data.movements;
  },
  // 14 Sep 2026 — real, read-only field-change history. Mirrors the
  // backend's own PartFieldChangeSerializer shape exactly
  // (apps/inventory/serializers.py).
  async history(id: string): Promise<PartFieldChange[]> {
    const { data } = await api.get(`/api/parts/${id}/history/`);
    return data.changes;
  },
};

export interface PartFieldChange {
  id:               string;
  field_name:       string;
  field_label:      string;
  old_value:        string;
  new_value:        string;
  changed_by_name:  string | null;
  changed_at:       string;
}

export const partUsagesApi = {
  async list(serviceRecordId: string): Promise<PartUsage[]> {
    const { data } = await api.get(`/api/service-records/${serviceRecordId}/part-usages/`);
    return data.results;
  },
  async create(serviceRecordId: string, payload: { part: string; quantity: number }):
    Promise<{ usage: PartUsage; warnings: string[] }> {
    const { data } = await api.post(`/api/service-records/${serviceRecordId}/part-usages/`, payload);
    return { usage: data.part_usage, warnings: data.warnings ?? [] };
  },
};

export const stockAdjustmentsApi = {
  async list(partId: string): Promise<StockAdjustment[]> {
    const { data } = await api.get(`/api/parts/${partId}/adjustments/`);
    return data.results;
  },
  async create(partId: string, payload: {
    quantity_change: number; reason: "restock" | "correction" | "damage"; notes?: string;
  }): Promise<StockAdjustment> {
    const { data } = await api.post(`/api/parts/${partId}/adjustments/`, payload);
    return data.adjustment;
  },
};

// Sprint 7, Task 7.3 — deliberately flat routes ("stock-opname/",
// not "inventory/stock-opname/") — confirmed against the real
// backend apps/inventory/urls.py, matching every other route in
// that file exactly.
export const stockOpnameApi = {
  async list(): Promise<StockOpnameSession[]> {
    const { data } = await api.get("/api/stock-opname/");
    return data.results;
  },
  async get(id: string): Promise<StockOpnameSession> {
    const { data } = await api.get(`/api/stock-opname/${id}/`);
    return data.session;
  },
  async start(partIds: string[]): Promise<StockOpnameSession> {
    const { data } = await api.post("/api/stock-opname/", { part_ids: partIds });
    return data.session;
  },
  async recordCounts(
    id: string, counts: { part_id: string; physical_count: number }[],
  ): Promise<StockOpnameSession> {
    const { data } = await api.patch(`/api/stock-opname/${id}/`, { counts });
    return data.session;
  },
  async complete(id: string): Promise<StockOpnameSession> {
    const { data } = await api.post(`/api/stock-opname/${id}/complete/`);
    return data.session;
  },
};

// ── Daftar Jasa — Phase 21, Task 21.3 (20 Oct 2026) ─────────────────────
// Must match VEHICLE_CLASSES in backend/apps/service/models.py — the backend
// test ServiceItemVehicleClassSyncTests reads this exact line and fails if
// the two lists ever differ. Keep it on one line, double-quoted.
export const VEHICLE_CLASSES = ["Sedan", "Hatchback", "MPV", "SUV", "Pick-up", "Truck"] as const;
export type VehicleClass = (typeof VEHICLE_CLASSES)[number];

export function isVehicleClass(value: string): value is VehicleClass {
  return (VEHICLE_CLASSES as readonly string[]).includes(value);
}

// 11 Dec 2026 — the frontend twin of normalise_vehicle_class() in
// backend/apps/service/models.py, which decides the price a customer pays:
// "suv", " SUV ", "Pick up", "pickup" -> the class; blank or off-list (e.g.
// "edan", "Compact") -> "" = no class = the jasa's default price. Same key rule
// as the backend's _class_key(): lower-case, drop all whitespace and "-".
// Change the two together.
function vehicleClassKey(value: string): string {
  return value.toLowerCase().replace(/\s+/g, "").replace(/-/g, "");
}

export function normaliseVehicleClass(value: string | null | undefined): VehicleClass | "" {
  if (!value) return "";
  const key = vehicleClassKey(value);
  return VEHICLE_CLASSES.find((c) => vehicleClassKey(c) === key) ?? "";
}

export interface ServiceItem {
  id:            string;
  name:          string;
  default_price: string;
  is_active:     boolean;
  // Only the classes with their own price; a missing class uses default_price.
  class_prices:  Partial<Record<VehicleClass, string>>;
  // 21 Oct 2026 (Phase 21, Task 21.4) — only when listed for one vehicle
  // (serviceItemsApi.list({ vehicleId })): this jasa's price for it.
  price_for_vehicle?: string | null;
  price_source?:      "class" | "default" | null;
  created_at:    string;
  updated_at:    string;
}

export interface ServiceItemChange {
  id:              string;
  field_label:     string;
  old_value:       string;
  new_value:       string;
  changed_by_name: string | null;
  changed_at:      string;
}

// Send only what changes. In class_prices, null removes that class's own price.
export interface ServiceItemPayload {
  name?:          string;
  default_price?: number;
  is_active?:     boolean;
  class_prices?:  Partial<Record<VehicleClass, number | null>>;
}

export const serviceItemsApi = {
  // vehicleId (21 Oct 2026, Task 21.4): also returns each jasa's price for
  // that vehicle, and the vehicle's class ("" when it has none).
  // priceGroup (27 Dec 2026): that price, for this price group (null = Reguler).
  async list(opts?: { includeInactive?: boolean; vehicleId?: string; priceGroup?: string | null }): Promise<{
    results: ServiceItem[]; can_edit: boolean; vehicle_class: string | null;
  }> {
    const { data } = await api.get("/api/service-items/", {
      params: {
        include_inactive: opts?.includeInactive ? "true" : undefined,
        vehicle: opts?.vehicleId || undefined,
        price_group: opts?.priceGroup || undefined,
      },
    });
    return { results: data.results, can_edit: data.can_edit, vehicle_class: data.vehicle_class ?? null };
  },
  async create(payload: ServiceItemPayload): Promise<ServiceItem> {
    const { data } = await api.post("/api/service-items/", payload);
    return data.service_item;
  },
  async update(id: string, payload: ServiceItemPayload): Promise<ServiceItem> {
    const { data } = await api.patch(`/api/service-items/${id}/`, payload);
    return data.service_item;
  },
  async history(id: string): Promise<ServiceItemChange[]> {
    const { data } = await api.get(`/api/service-items/${id}/history/`);
    return data.changes;
  },
};

// 12 Dec 2026 — the brand/model list for "Cocok untuk kendaraan".
export const vehicleCatalogApi = {
  async get(): Promise<VehicleCatalog> {
    const { data } = await api.get("/api/vehicle-catalog/");
    return { brands: data.brands, earliest_year: data.earliest_year, latest_year: data.latest_year };
  },
  // "+ Model baru": adds a model for this shop (or returns the existing
  // spelling if it is already listed). Returns the stored name.
  async addModel(brand: string, name: string): Promise<{ name: string; created: boolean }> {
    const { data } = await api.post("/api/vehicle-catalog/models/", { brand, name });
    return { name: data.name, created: data.created };
  },
};
