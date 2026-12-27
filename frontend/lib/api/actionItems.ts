// =============================================================================
// === frontend/lib/api/actionItems.ts ===
// =============================================================================
// 14 Dec 2026 — GET /api/dashboard/action-items/: what is waiting for the
// owner ("Perlu tindakan Anda" on Ringkasan, and the count badges).
// See backend/apps/workorders/action_items.py.
import api from "@/lib/api";

export interface PendingEstimateItem {
  id:            string;
  number:        string;
  vehicle_id:    string;
  vehicle_plate: string;
  vehicle_model: string;
  customer_name: string;
  total:         string;   // "2350000.00"
  line_count:    number;
  created_at:    string;
}

export interface ReadyWorkOrderItem {
  id:               string;
  number:           string;
  vehicle_id:       string;
  vehicle_plate:    string;
  vehicle_model:    string;
  customer_name:    string;
  assigned_to_name: string | null;
  // False when no responsible mechanic is set — the backend refuses to close
  // it, so the card sends Made to the WO page instead.
  can_close:        boolean;
  waiting_since:    string;
}

// 27 Dec 2026 — finished, but no invoice issued yet.
export interface UnbilledJobItem {
  id:                string;
  number:            string;
  vehicle_id:        string;
  vehicle_plate:     string;
  customer_name:     string;
  service_record_id: string;
  service_date:      string;
  invoice_id:        string | null;  // a draft, when there is one
}

export interface ActionItems {
  // Estimates waiting + WOs ready to close + jobs not billed — the Work Order badge.
  total: number;
  estimates_pending: { count: number; results: PendingEstimateItem[] };
  work_orders_ready: { count: number; results: ReadyWorkOrderItem[] };
  jobs_unbilled:     { count: number; results: UnbilledJobItem[] };
  // Same rule as /api/parts/restock-alerts/ — the Spare Parts badge.
  restock: { count: number; out_of_stock_count: number };
}

export const actionItemsApi = {
  async get(): Promise<ActionItems> {
    const { data } = await api.get("/api/dashboard/action-items/");
    return data;
  },
};

/** "9+" past nine, nothing for zero — badges stay short. */
export function badgeText(count: number | null | undefined): string | null {
  if (!count || count <= 0) return null;
  return count > 9 ? "9+" : String(count);
}
