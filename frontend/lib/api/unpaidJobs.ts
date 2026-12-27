// =============================================================================
// === frontend/lib/api/unpaidJobs.ts ===
// =============================================================================
// 27 Dec 2026 — a vehicle whose last job isn't billed or paid gets no new job
// (backend/apps/workorders/unpaid_jobs.py). Every place that starts a job can
// get a 409 with this report; components/vehicles/UnpaidJobs.tsx shows it.
import api from "@/lib/api";

export interface UnpaidJobItem {
  // UNBILLED: no invoice yet. DRAFT: not issued. UNPAID: money owed.
  // NOT_DUE: money owed, due date not reached (never blocks).
  kind: "UNBILLED" | "DRAFT" | "UNPAID" | "NOT_DUE";
  vehicle_id:        string;
  vehicle_plate:     string;
  work_order_number: string | null;
  service_record_id: string;
  service_date:      string;
  invoice_id:        string | null;
  invoice_number:    string | null;
  due_date:          string | null;
  amount:            string | null;
}

export interface UnpaidJobsReport {
  blocked:        boolean;
  message:        string;
  under_contract: boolean;
  items:          UnpaidJobItem[];
  other_vehicles: UnpaidJobItem[];
  can_override:   boolean;  // the owner, and every bill has been issued
  must_bill:      boolean;
}

export interface UnpaidJobsPage extends UnpaidJobsReport {
  past_overrides: {
    date: string; allowed_by: string | null; reason: string; amount: string; invoices: string;
    estimate_number: string | null; work_order_number: string | null;
  }[];
}

export const unpaidJobsApi = {
  async get(vehicleId: string): Promise<UnpaidJobsPage> {
    const { data } = await api.get(`/api/vehicles/${vehicleId}/unpaid-jobs/`);
    return data;
  },
};

/** The report, if `err` is this rule's 409; otherwise null. */
export function unpaidJobsFromError(err: unknown): UnpaidJobsReport | null {
  const response = (err as { response?: { status?: number; data?: { code?: string; unpaid?: UnpaidJobsReport } } } | null)?.response;
  return response?.status === 409 && response.data?.code === "UNPAID_JOBS" ? response.data.unpaid ?? null : null;
}

/** Where to go to finish this bill. */
export function unpaidJobHref(item: UnpaidJobItem): string {
  if (item.kind === "UNBILLED") return `/dashboard/vehicle-detail?id=${item.vehicle_id}&tagih=${item.service_record_id}`;
  return `/dashboard/invoice-detail?id=${item.invoice_id}${item.kind === "DRAFT" ? "" : "#bayar"}`;
}
