// =============================================================================
// === frontend/lib/api/invoicing.ts ===
// =============================================================================
import api from "@/lib/api";
import { CustomerType } from "@/lib/api/service";

export interface InvoiceLineItem {
  id:          string;
  kind:        "part" | "labor";
  description: string;
  quantity:    string;
  unit_price:  string;
  part:        string | null;
  part_name:   string | null;
  subtotal:    string;
}

export type InvoiceStatus = "DRAFT" | "ISSUED" | "PARTIALLY_PAID" | "PAID" | "CANCELLED";

export interface Invoice {
  id:                     string;
  service_record:         string;
  vehicle_id:             string;
  number:                 string;
  sequence_number:        number;
  year:                   number;
  customer_name_snapshot: string;
  // 9 Oct 2026 — PPh 23 + PPh Final UMKM patch. Read-only, sourced
  // server-side from service_record.vehicle.customer.customer_type —
  // the invoice payment form uses this to decide whether to show the
  // optional PPh23-withheld field at all (only ever meaningful for an
  // INSTITUTIONAL customer).
  customer_type:          CustomerType;
  license_plate_snapshot: string;
  // Made's own explicit reason, confirmed 31 Jul: a specific
  // mechanic must be identifiable on every invoice, even for
  // routine work, so he can go back and question that person
  // directly if the same car has an issue again. Frozen at
  // invoice-creation time, same discipline as
  // customer_name_snapshot/license_plate_snapshot — the Mechanic
  // roster can change later without altering what an already-issued
  // invoice says. The backend hard-blocks invoice creation entirely
  // if the originating WorkOrder has no mechanic assigned, so this
  // is never actually blank on a real invoice, though the type
  // still allows it defensively.
  mechanic_name_snapshot: string;
  status:                 InvoiceStatus;
  deposit_amount:         string;
  // 15 Sep 2026 -- real, deliberately nullable: no due date has been
  // set for this invoice. Never appears alongside a "make this
  // required" flow -- invoices created before this field existed,
  // and any new invoice where a due date genuinely wasn't discussed
  // at intake, both have this as null, honestly.
  due_date:                string | null;
  // 27 Dec 2026 — part id -> price agreed on the estimate. Only sent for one
  // DRAFT invoice (GET /api/invoices/<id>/), never in lists.
  agreed_part_prices?:     Record<string, string>;
  // Same request: the price group of this job, null = Reguler (Golongan Harga).
  price_group?:            string | null;
  // A real, derived field from the backend (Invoice.is_overdue,
  // models.py) -- never settable, never stored independently of
  // due_date/status. True only when due_date is set, has passed, AND
  // status is ISSUED or PARTIALLY_PAID -- a PAID or CANCELLED invoice
  // is never "overdue" regardless of how late its due date was.
  is_overdue:              boolean;
  line_items:              InvoiceLineItem[];
  subtotal:               string;
  total:                  string;
  balance_due:            string;
  created_by:             string | null;
  created_by_name:        string | null;
  created_at:             string;
}

export interface LaborLinePayload {
  description: string;
  quantity:    number;
  unit_price:  number;
}

// 19 Oct 2026 (Phase 21, Task 21.2) -- one suggested jasa line for the
// "Buat Invoice" form. source "estimate" = priced from the approved
// estimate; "work_order" = added on the WO, no agreed price (unit_price null).
export interface SuggestedLaborLine {
  description: string;
  quantity:    string;
  unit_price:  string | null;
  // 21 Oct 2026 (Task 21.4): "price_list" = added on the WO from Daftar Jasa,
  // priced for the vehicle's class (price_source "class") or the default.
  source:      "estimate" | "work_order" | "price_list";
  price_source?:  "class" | "default";
  vehicle_class?: string;
}

export const invoicesApi = {
  async create(serviceRecordId: string, laborLines: LaborLinePayload[]): Promise<Invoice> {
    const { data } = await api.post(`/api/service-records/${serviceRecordId}/invoice/`, {
      labor_lines: laborLines,
    });
    return data.invoice;
  },
  // 19 Oct 2026 (Phase 21, Task 21.2) -- read-only suggestions; creates nothing.
  async suggestedLaborLines(serviceRecordId: string): Promise<SuggestedLaborLine[]> {
    const { data } = await api.get(`/api/service-records/${serviceRecordId}/invoice/suggested-lines/`);
    return data.labor_lines;
  },
  // 15 Sep 2026 -- real, previously-missing global invoice list.
  // Server-side filtering (status/overdue/search) -- no client-side
  // filtering fallback, since this is a real, potentially large,
  // shop-wide list, unlike a small per-org list like customersApi's
  // own client-side name filter.
  // 15 Dec 2026 -- status "UNPAID" = Diterbitkan + Dibayar Sebagian: every
  // invoice a payment can still be recorded against ("Catat Bayar").
  async list(opts?: { status?: InvoiceStatus | "UNPAID"; overdue?: boolean; search?: string }): Promise<Invoice[]> {
    const { data } = await api.get("/api/invoices/", {
      params: {
        status: opts?.status,
        overdue: opts?.overdue ? "true" : undefined,
        search: opts?.search || undefined,
      },
    });
    return data.invoices;
  },
  async get(id: string): Promise<Invoice> {
    const { data } = await api.get(`/api/invoices/${id}/`);
    return data.invoice;
  },
  async updateStatus(id: string, status: InvoiceStatus): Promise<Invoice> {
    const { data } = await api.patch(`/api/invoices/${id}/status/`, { status });
    return data.invoice;
  },
  // Made's own ask, 31 Jul: a real, downloadable PDF for LUNAS
  // invoices so SA/cashier can forward it themselves via their own
  // WhatsApp — same manual-download pattern already built for
  // Estimate quotations. Gated to PAID only, backend-side (confirmed
  // with Chris) — this call will fail with a real 409 message if
  // attempted on any other status; the caller should only expose the
  // button when invoice.status === "PAID" in the first place.
  // Returns a real Blob, not JSON — same reasoning as
  // estimatesApi.downloadQuotationPdf: this API needs a bearer token
  // in a header, which a plain <a href> link can't attach.
  async downloadPdf(id: string): Promise<Blob> {
    const { data } = await api.get(`/api/invoices/${id}/receipt.pdf`, { responseType: "blob" });
    return data;
  },
  // 22 Oct 2026 (Phase 21, Task C1) -- jasa lines on a DRAFT invoice. Each
  // returns the whole updated invoice. Refused (409) once issued/cancelled.
  async addLaborLine(invoiceId: string, payload: LaborLinePayload): Promise<Invoice> {
    const { data } = await api.post(`/api/invoices/${invoiceId}/line-items/`, payload);
    return data.invoice;
  },
  async updateLaborLine(lineId: string, payload: LaborLinePayload): Promise<Invoice> {
    const { data } = await api.patch(`/api/invoices/line-items/${lineId}/`, payload);
    return data.invoice;
  },
  async removeLaborLine(lineId: string): Promise<Invoice> {
    const { data } = await api.delete(`/api/invoices/line-items/${lineId}/`);
    return data.invoice;
  },
  // 22 Oct 2026 (Phase 21, Task C2) -- parts on a DRAFT invoice. Adding and
  // returning post to the books and can be stopped by the readiness gate
  // (409 with "blocks"); "not charged" moves nothing.
  async addPartLine(invoiceId: string, payload: { part: string; quantity: number; unit_price?: number }): Promise<Invoice> {
    const { data } = await api.post(`/api/invoices/${invoiceId}/part-lines/`, payload);
    return data.invoice;
  },
  // quantity omitted = the whole line (23 Oct 2026: partial is allowed).
  async returnPartLine(lineId: string, quantity?: number): Promise<Invoice> {
    const { data } = await api.post(`/api/invoices/part-lines/${lineId}/return/`, quantity === undefined ? {} : { quantity });
    return data.invoice;
  },
  async markPartNotCharged(lineId: string, quantity?: number): Promise<Invoice> {
    const { data } = await api.post(`/api/invoices/part-lines/${lineId}/not-charged/`, quantity === undefined ? {} : { quantity });
    return data.invoice;
  },
};
