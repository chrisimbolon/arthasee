// =============================================================================
// === frontend/lib/api/workorders.ts ===
// =============================================================================
import api from "@/lib/api";

import { InvoiceStatus } from "@/lib/api/invoicing";

export type WorkOrderStatus = "OPEN" | "IN_PROGRESS" | "QC" | "DONE" | "CANCELLED";

export interface WorkOrderJobLine {
  id:          string;
  work_order:  string;
  // Optional grouping into a WorkOrderStage — null for the
  // overwhelming majority of job lines (routine, single-visit
  // repairs never use stages at all). See WorkOrderStage below.
  stage:       string | null;
  description: string;
  // 21 Oct 2026 (Phase 21, Task 21.4) — the Daftar Jasa item, if picked from it.
  service_item?: string | null;
  // Made's own confirmed handwritten note, 4 Aug: "Pekerjaan
  // bertahap: jam mulai – jam selesai" — real per-step timing now,
  // mirroring WorkOrderStage's own exact shape. is_done is a
  // read-only derived value on the backend (Option B, Chris's own
  // call: completed_at is the only real stored fact, never a
  // separately-writable field that could drift out of sync) — still
  // useful here for simple boolean reads, just never write to it
  // directly; use the toggle endpoint instead.
  is_done:      boolean;
  started_at:   string | null;
  completed_at: string | null;
  // Computed on the backend (WorkOrderJobLine.is_locked in
  // models.py) — true once the whole WorkOrder is DONE/CANCELLED, or
  // once this line's own stage is completed even while the WorkOrder
  // overall still has other open stages. Edit/delete UI should key
  // off this directly rather than re-deriving the same rule
  // client-side from wo.status and stage.completed_at separately.
  is_locked:   boolean;
  created_at:  string;
}

export interface WorkOrderMaterialLine {
  id:                 string;
  work_order:         string;
  part:               string;
  part_name:          string;
  unit:               string;
  quantity:           string;
  // 16 Oct 2026 (Phase 21, Task 21.1) -- unit_price_at_time/subtotal
  // removed: no price on a Work Order (Made, 12 Sep note).
  created_at:         string;
}

// A real, lightweight roster entry — not a login-capable user itself
// (13 Dec 2026: a mechanic MAY get an optional phone + PIN login, see
// MechanicLogin below — a separate identity, never an owner account).
// Exists purely so a dashboard can honestly count "how many
// mechanics are currently working" against a real total, rather
// than a fabricated stat — Made's own words: "kenapa mechanic hanya
// 3 yg kerja? 3 dari 6". No delete — see mechanicsApi.remove's own
// absence below; deactivation via update() is the only removal path.
export interface Mechanic {
  id:         string;
  name:       string;
  is_active:  boolean;
  // 29 Aug 2026 — Made's own confirmed real request: a real monthly
  // labor-revenue target per mechanic, Rp15.000.000 default —
  // adjustable per mechanic, not a hardcoded constant.
  monthly_target: string;
  created_at: string;
  // 13 Dec 2026 — the mechanic's phone + PIN login; null = never set up.
  login: MechanicLogin | null;
}

// 13 Dec 2026 — read-only here; changed through mechanicsApi's
// activateLogin / resetPin / deactivateLogin. Never contains the PIN.
export interface MechanicLogin {
  phone:         string;          // "6281234567890"
  phone_display: string;          // "0812-3456-7890"
  email:         string;
  is_active:     boolean;
  is_locked:     boolean;         // 5 wrong PINs -> locked 15 minutes
  locked_until:  string | null;
  last_login_at: string | null;
  pin_sent_at:   string | null;
}

export interface MechanicPinResult {
  mechanic:   Mechanic;
  email_sent: boolean;
  message:    string;
  // Local development only (backend DEBUG + no email provider).
  dev_pin?:   string;
}

// Made's own request: a custom, per-repair breakdown of heavy jobs
// (collision, overhaul) into named stages — body work, painting,
// reassembly, etc. — each with its own start/complete clock time,
// eventually feeding a "Vehicle Timeline" view Made can check
// remotely without being physically at the shop. Deliberately
// optional and additive: a routine job's WorkOrder simply has zero
// stages, and nothing about its UI or data changes because of that.
export interface WorkOrderStage {
  id:            string;
  work_order:    string;
  name:          string;
  sequence:      number;
  // Optional — nothing about starting/completing a stage requires
  // an assignment, same "trust human judgment" philosophy as
  // completing a stage never requiring all its job lines done.
  assigned_to:      string | null;
  assigned_to_name: string | null;
  // Nullable override of the backend's shared default duration
  // threshold — a genuinely heavy stage (body repair, painting)
  // legitimately takes longer than routine work without being a
  // real problem.
  expected_duration_hours: string | null;
  started_at:    string | null;
  completed_at:  string | null;
  // Made's own literal example: a job taking longer than expected.
  // Computed on the backend, never stored — see is_overdue on
  // WorkOrder below for the same pattern.
  is_overdue:    boolean;
  // Only the job lines currently grouped under this specific stage —
  // a convenience view, not a separate source of truth from
  // WorkOrder.job_lines' own flat list.
  job_lines:     WorkOrderJobLine[];
  created_at:    string;
}

export interface WorkOrder {
  id:                  string;
  vehicle:             string;
  vehicle_plate:       string;
  customer_name:       string;
  number:              string;
  sequence_number:     number;
  status:              WorkOrderStatus;
  odometer_km_intake:  number | null;
  received_by:         string;
  notes:               string;
  // Made's own request — "jam mulai dikerjakan," the exact clock
  // time work actually began, not just the date. Set automatically
  // the instant status first moves to IN_PROGRESS — see the
  // backend's WorkOrder.mark_started() for the exact rule. Stays
  // null forever for a Work Order with no Estimate origin; per
  // Made's own phrasing, this concept only applies to a Work Order
  // born from an approved Estimate.
  work_started_at:     string | null;
  // Made's own literal example: an oil change + brake pads taking
  // more than 2 hours. Computed on read, never stored.
  is_overdue:          boolean;
  // Made's own explicit reason, confirmed 31 Jul: a specific
  // mechanic must be identifiable on every job, even routine work,
  // so he can go back and question that person directly if the same
  // car has an issue again. Distinct from each WorkOrderStage's own
  // assigned_to (see WorkOrderStage below) — that one only applies
  // to heavy, multi-phase jobs; this is the single mechanic
  // responsible for the job as a whole, the common case for most
  // real work. Optional here — the real hard requirement ("no
  // invoice without a mechanic assigned") is enforced at invoice-
  // creation time on the backend, not here.
  assigned_to:         string | null;
  assigned_to_name:    string | null;
  service_record:      string | null;
  job_lines:           WorkOrderJobLine[];
  material_lines:      WorkOrderMaterialLine[];
  stages:              WorkOrderStage[];
  created_by:          string | null;
  created_by_name:     string | null;
  created_at:          string;
  updated_at:          string;
}

// Lighter shape returned by the list endpoint — no nested lines,
// matching WorkOrderListSerializer on the backend.
export type WorkOrderSummary = Omit<WorkOrder, "job_lines" | "material_lines" | "stages">;

export interface WorkOrderIntakePayload {
  odometer_km_intake?: number;
  received_by?:        string;
  notes?:               string;
  // null explicitly clears the assignment, undefined leaves it
  // untouched — same "omit vs. null" distinction already used
  // elsewhere in this API.
  assigned_to?:        string | null;
}

// The real backend for all four of Made's own numbered Owner
// Dashboard requirements from the 28 Jul meeting — one aggregating
// call for one dashboard screen, rather than four separate ones.
export interface DashboardSummary {
  mechanics: { active: number; working: number };
  vehicles_cleared: { count: number; period: "today" | "week" | "month" | "year" };
  work_orders: { queued: number; in_progress: number };
  overdue: {
    work_orders: Array<{
      id: string; number: string; vehicle_plate: string;
      work_started_at: string; hours_elapsed: number;
    }>;
    stages: Array<{
      id: string; name: string; work_order_id: string; work_order_number: string;
      started_at: string; hours_elapsed: number;
    }>;
  };
}

export const workOrdersApi = {
  async list(vehicleId: string): Promise<WorkOrderSummary[]> {
    const { data } = await api.get(`/api/vehicles/${vehicleId}/work-orders/`);
    return data.results;
  },
  async create(vehicleId: string, payload: WorkOrderIntakePayload & { unpaid_reason?: string } = {}): Promise<WorkOrder> {
    const { data } = await api.post(`/api/vehicles/${vehicleId}/work-orders/`, payload);
    return data.work_order;
  },
  async get(id: string): Promise<WorkOrder> {
    const { data } = await api.get(`/api/work-orders/${id}/`);
    return data.work_order;
  },
  async update(id: string, payload: WorkOrderIntakePayload): Promise<WorkOrder> {
    const { data } = await api.put(`/api/work-orders/${id}/`, payload);
    return data.work_order;
  },
  // Only ever OPEN/IN_PROGRESS/QC — DONE and CANCELLED go through
  // close()/cancel() below, which carry real side effects a bare
  // status write must never trigger implicitly (matches the
  // backend's own explicit split). Moving into IN_PROGRESS also
  // silently sets work_started_at server-side — nothing extra to
  // pass here, the caller just sees it appear in the response.
  async updateStatus(id: string, status: "OPEN" | "IN_PROGRESS" | "QC"): Promise<WorkOrder> {
    const { data } = await api.patch(`/api/work-orders/${id}/status/`, { status });
    return data.work_order;
  },
  async close(id: string, serviceDate?: string): Promise<WorkOrder> {
    const { data } = await api.post(`/api/work-orders/${id}/close/`, serviceDate ? { service_date: serviceDate } : {});
    return data.work_order;
  },
  async cancel(id: string): Promise<WorkOrder> {
    const { data } = await api.post(`/api/work-orders/${id}/cancel/`);
    return data.work_order;
  },
  // Made's own confirmed answer, 1 Aug: an internal, no-price job
  // ticket for the mechanic, available the moment "Mulai Dikerjakan"
  // is clicked. Returns a real Blob, not JSON — same reasoning as
  // estimatesApi.downloadQuotationPdf: this API authenticates with a
  // bearer token in a header, which a plain <a href> has no way to
  // attach, so the caller fetches through this same authenticated
  // axios instance and triggers the download manually. Backend hard-
  // gates on status !== "OPEN" (409 otherwise) — deliberately NOT
  // work_started_at, which is Estimate-only and stays null forever
  // for a direct-entry WorkOrder. This method doesn't duplicate that
  // check; the caller is expected to only offer it once wo.status
  // has left "OPEN".
  async downloadJobTicketPdf(id: string): Promise<Blob> {
    const { data } = await api.get(`/api/work-orders/${id}/job-ticket.pdf`, { responseType: "blob" });
    return data;
  },
};

export const workOrderJobLinesApi = {
  // stageId is optional — omit it entirely for a routine, unstaged
  // job line, exactly as this already worked before stages existed.
  async create(workOrderId: string, description: string, stageId?: string, serviceItemId?: string): Promise<WorkOrderJobLine> {
    const { data } = await api.post(`/api/work-orders/${workOrderId}/job-lines/`, {
      description, ...(stageId ? { stage: stageId } : {}),
      ...(serviceItemId ? { service_item: serviceItemId } : {}),
    });
    return data.job_line;
  },
  async toggle(id: string): Promise<WorkOrderJobLine> {
    const { data } = await api.patch(`/api/work-orders/job-lines/${id}/toggle/`);
    return data.job_line;
  },
  // Chris's own explicit ask, 2 Aug: a job line had no way to fix a
  // typo or remove a wrongly-added item at all before this — only
  // toggle/assign-stage existed. Backend hard-blocks once
  // job_line.is_locked (409) — this method doesn't duplicate that
  // check; the caller is expected to only offer these once
  // !line.is_locked.
  async update(id: string, description: string): Promise<WorkOrderJobLine> {
    const { data } = await api.put(`/api/work-orders/job-lines/${id}/`, { description });
    return data.job_line;
  },
  async remove(id: string): Promise<void> {
    await api.delete(`/api/work-orders/job-lines/${id}/`);
  },
  // Moves an existing job line into a stage, or clears it back to
  // unstaged with stageId = null — lets a line created before any
  // stage existed get grouped in later.
  async assignStage(id: string, stageId: string | null): Promise<WorkOrderJobLine> {
    const { data } = await api.patch(`/api/work-orders/job-lines/${id}/assign-stage/`, { stage: stageId });
    return data.job_line;
  },
};

export const workOrderMaterialLinesApi = {
  async create(workOrderId: string, payload: { part: string; quantity: number }): Promise<WorkOrderMaterialLine> {
    const { data } = await api.post(`/api/work-orders/${workOrderId}/material-lines/`, payload);
    return data.material_line;
  },
  // Deleting reverses the stock it deducted — see the backend's own
  // WorkOrderMaterialLineDetailView docstring for why. reason
  // distinguishes a genuine customer cancellation (Made's own
  // described scenario) from a plain data-entry correction, so the
  // audit trail stays honest about which actually happened.
  async remove(id: string, reason: "correction" | "customer_cancelled_part" = "correction"): Promise<void> {
    await api.delete(`/api/work-orders/material-lines/${id}/`, { data: { reason } });
  },
};

export const workOrderStagesApi = {
  async create(workOrderId: string, name: string): Promise<WorkOrderStage> {
    const { data } = await api.post(`/api/work-orders/${workOrderId}/stages/`, { name });
    return data.stage;
  },
  async update(
    id: string,
    payload: { name?: string; sequence?: number; assigned_to?: string | null; expected_duration_hours?: string | null },
  ): Promise<WorkOrderStage> {
    const { data } = await api.put(`/api/work-orders/stages/${id}/`, payload);
    return data.stage;
  },
  async remove(id: string): Promise<void> {
    // Never deletes the job lines grouped under it — see the
    // backend's own WorkOrderStageDetailView.delete() docstring.
    await api.delete(`/api/work-orders/stages/${id}/`);
  },
  async start(id: string): Promise<WorkOrderStage> {
    const { data } = await api.post(`/api/work-orders/stages/${id}/start/`);
    return data.stage;
  },
  async complete(id: string): Promise<WorkOrderStage> {
    const { data } = await api.post(`/api/work-orders/stages/${id}/complete/`);
    return data.stage;
  },
};

export const mechanicsApi = {
  async list(): Promise<Mechanic[]> {
    const { data } = await api.get("/api/mechanics/");
    return data.results;
  },
  async create(name: string): Promise<Mechanic> {
    const { data } = await api.post("/api/mechanics/", { name });
    return data.mechanic;
  },
  // No remove() — deliberately. Deactivation (update with
  // is_active: false) is the only removal path; see Mechanic's own
  // docstring in the backend for why a hard delete is never exposed.
  async update(id: string, payload: { name?: string; is_active?: boolean; monthly_target?: number | string }): Promise<Mechanic> {
    const { data } = await api.put(`/api/mechanics/${id}/`, payload);
    return data.mechanic;
  },
  // 13 Dec 2026 — mechanic phone + PIN login. Turning it on (or
  // changing the phone/email) always emails a NEW PIN to the mechanic.
  async activateLogin(id: string, phone: string, email: string): Promise<MechanicPinResult> {
    const { data } = await api.post(`/api/mechanics/${id}/login/`, { phone, email });
    return data;
  },
  async resetPin(id: string): Promise<MechanicPinResult> {
    const { data } = await api.post(`/api/mechanics/${id}/login/reset-pin/`);
    return data;
  },
  async deactivateLogin(id: string): Promise<Mechanic> {
    const { data } = await api.delete(`/api/mechanics/${id}/login/`);
    return data.mechanic;
  },
};

// B2 in the sprint review — a full roster of everything currently in
// motion across the shop, not just the overdue subset the Owner
// Dashboard's own summary already surfaces.
export interface ActiveJob {
  id:                     string;
  number:                 string;
  vehicle_plate:          string;
  customer_name:          string;
  status:                 WorkOrderStatus;
  elapsed_since:          string;
  // Deliberately an approximation for a direct-entry WorkOrder (no
  // Estimate origin) — see the backend's own ActiveJobsView
  // docstring for exactly why work_started_at can be null there,
  // falling back to created_at instead.
  elapsed_hours:          number;
  current_stage_name:     string | null;
  current_stage_mechanic: string | null;
  is_overdue:             boolean;
}

export const activeJobsApi = {
  async list(): Promise<ActiveJob[]> {
    const { data } = await api.get("/api/work-orders/active/");
    return data.results;
  },
};

// 16 Sep 2026 -- real, previously-missing global work order master
// list ("Pekerjaan Aktif" broadened into a full historical+active
// roster). Deliberately separate from ActiveJob/activeJobsApi above
// -- that one stays exactly as it is, hard-scoped to open statuses
// with its own elapsed-time-focused shape; this covers every real
// status with its own real payment-status logic.
export interface WorkOrderMasterListRow {
  id:                string;
  number:            string;
  created_at:        string;
  customer_name:     string;
  vehicle_plate:     string;
  vehicle_model:     string;
  assigned_to_name:  string | null;
  status:            WorkOrderStatus;
  // Raw Invoice.status, or null when no Invoice exists for this WO
  // yet -- DRAFT/ISSUED/PARTIALLY_PAID/PAID/CANCELLED, the same real
  // values InvoiceStatus already covers elsewhere in this app.
  payment_status:    InvoiceStatus | null;
  // 16 Oct 2026 (Phase 21, Task 21.1) -- total/total_is_final removed:
  // no price on a Work Order (Made, 12 Sep note).
  // 15 Dec 2026 -- photos on this WO (phone list, "Foto ke WO").
  photo_count:       number;
}

// 15 Dec 2026 -- "ACTIVE" = Antrean + Dikerjakan + QC (GET /api/work-orders/?status=ACTIVE).
export type WorkOrderListFilter = WorkOrderStatus | "ACTIVE";

// 26 Dec 2026 -- mechanic/payment/date/brand/model (backend: list_filters.py).
export interface WorkOrderListParams {
  status?:    WorkOrderListFilter;
  search?:    string;
  mechanic?:  string;
  payment?:   string;
  date_from?: string;
  date_to?:   string;
  brand?:     string;
  model?:     string;
}

// Only what this shop's own Work Orders contain.
export interface WorkOrderFilterOptions {
  mechanics: { id: string; name: string }[];
  brands:    { code: string; label: string; models: string[] }[];
}

export const workOrderMasterListApi = {
  async list(opts: WorkOrderListParams = {}): Promise<WorkOrderMasterListRow[]> {
    const { data } = await api.get("/api/work-orders/", { params: { ...opts, search: opts.search || undefined } });
    return data.results;
  },
  async filterOptions(): Promise<WorkOrderFilterOptions> {
    const { data } = await api.get("/api/work-orders/filter-options/");
    return data;
  },
};

export const dashboardApi = {
  async summary(period: "today" | "week" | "month" | "year" = "today"): Promise<DashboardSummary> {
    const { data } = await api.get("/api/dashboard/summary/", { params: { period } });
    return data;
  },
};

// 29 Aug 2026 — Made's own confirmed real request: real monthly
// labor-revenue tracking per mechanic against their own
// monthly_target.

export interface MechanicMonthlyProgressRow {
  mechanic_id:        string;
  mechanic_name:       string;
  monthly_target:      string;
  // Real, labor-only (kind="labor") revenue from genuinely DONE
  // WorkOrders assigned to this mechanic, invoiced within the given
  // month — see the backend's own mechanic_monthly_progress()
  // docstring for the exact calculation basis. Never parts revenue.
  labor_revenue:       string;
  percent_of_target:   string;
}

export interface MechanicMonthlyProgressResponse {
  year:      number;
  month:     number;
  mechanics: MechanicMonthlyProgressRow[];
}

export const mechanicProgressApi = {
  // year/month both optional — omit for the current real calendar
  // month, matching the backend's own default.
  async monthly(year?: number, month?: number): Promise<MechanicMonthlyProgressResponse | null> {
    try {
      const { data } = await api.get("/api/mechanics/monthly-progress/", { params: { year, month } });
      return data;
    } catch {
      // Mirrors this whole API module's own "missing org -> null"
      // pattern used throughout the codebase's reporting endpoints —
      // a real, expected state a page should render gracefully.
      return null;
    }
  },
};
