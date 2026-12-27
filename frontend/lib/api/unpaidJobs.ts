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

/**
 * May "Buat Estimasi" / "Buat Work Order" be used on this vehicle? They are off
 * whenever the server would refuse this person whatever they do. For the owner
 * they stay on when every bill is issued: clicking asks for his reason.
 * null (still loading, or it failed) = on; the server checks anyway.
 */
export function newJobGate(report: UnpaidJobsReport | null): { disabled: boolean; reason?: string } {
  if (!report || !report.blocked || report.can_override) return { disabled: false };
  const names = report.items
    .filter((item) => item.kind !== "NOT_DUE")
    .map((item) => (item.work_order_number ? `WO #${item.work_order_number}` : item.invoice_number ?? "sebelumnya"));
  const shown = names.length > 3 ? [...names.slice(0, 2), `${names.length - 2} lainnya`] : names;
  const list = shown.length > 1 ? `${shown.slice(0, -1).join(", ")} dan ${shown[shown.length - 1]}` : shown[0];
  return {
    disabled: true,
    reason: report.must_bill
      ? `Selesaikan dulu invoice ${list}.`
      : `Invoice ${list} belum lunas. Catat bayarnya dulu, atau minta izin pemilik bengkel.`,
  };
}

/** Where to go to finish this bill. */
export function unpaidJobHref(item: UnpaidJobItem): string {
  if (item.kind === "UNBILLED") return `/dashboard/vehicle-detail?id=${item.vehicle_id}&tagih=${item.service_record_id}`;
  return `/dashboard/invoice-detail?id=${item.invoice_id}${item.kind === "DRAFT" ? "" : "#bayar"}`;
}
