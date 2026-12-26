"use client";
// =============================================================================
// === frontend/app/dashboard/active-jobs/page.tsx ===
// =============================================================================
// 16 Sep 2026 -- broadened from a narrow "currently in motion" roster
// (B2 in the original sprint review) into the real global Work Order
// master list -- Chris's own confirmed design, 16 Sep: front-desk
// staff shouldn't have to open a specific Vehicle/Customer page just
// to answer "is my car ready?" Now covers every real status
// (Antrean/Sedang Dikerjakan/QC/Selesai/Dibatalkan), with real
// server-side search and its own real payment-status column.
//
// Deliberately calls the NEW workOrderMasterListApi (GET
// /api/work-orders/), NOT the old activeJobsApi (GET /api/work-
// orders/active/) -- that endpoint stays untouched for whatever else
// may depend on its own narrow, elapsed-time-focused shape. This
// page no longer shows elapsed-time/is_overdue at all -- a real,
// deliberate drop, not an oversight: the confirmed column spec
// (WO #, Tanggal, Pelanggan, Plat/Kendaraan, Mekanik, Status
// Pekerjaan, Status Pembayaran, Total) doesn't include it, and a
// full historical roster spanning Selesai/Dibatalkan makes "how long
// has this been running" far less meaningful than it was on a
// strictly-active-only view.
//
// 16 Oct 2026 (Phase 21, Task 21.1) -- the Total column is gone. Made's
// rule (12 Sep note): "Di WO tidak boleh muncul harga!" The backend no
// longer sends total/total_is_final either.
//
// 15 Dec 2026 ("WO di HP", Phase 3) -- three additions, the table itself is
// unchanged:
//   - "Aktif" tab (Antrean + Dikerjakan + QC). The phone's WO Aktif button
//     and bottom bar open it (?status=aktif); the sidebar still opens Semua.
//   - On phones the table becomes one card per WO (.jobs-cards in
//     globals.css), with its photo count, and QC rows say "Siap ditutup".
//   - ?untuk=foto -- "Foto ke WO" from Ringkasan: pick a WO, land on its
//     photos (work-order-detail ...#foto).
//   The chosen tab lives in the URL, so Back from a WO returns to it.
//
// 26 Dec 2026 -- filters for mechanic, date, payment and brand/model (Pak
// Made), also in the URL: WorkOrderFilterBar and lib/workOrderFilters.ts.
import WorkOrderFilterBar from "@/components/workorders/WorkOrderFilterBar";
import { InvoiceStatus } from "@/lib/api/invoicing";
import { WorkOrderListFilter, WorkOrderMasterListRow, WorkOrderStatus, workOrderMasterListApi } from "@/lib/api/workorders";
import { activeFilterCount, filterParams, filtersFromParams, WorkOrderFilters, writeFilters } from "@/lib/workOrderFilters";
import { Camera, ChevronRight, Loader2, Search, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

type Tab = "ALL" | WorkOrderListFilter;

const STATUS_TABS: { id: Tab; label: string }[] = [
  { id: "ALL",         label: "Semua" },
  { id: "ACTIVE",      label: "Aktif" },
  { id: "OPEN",        label: "Antrean" },
  { id: "IN_PROGRESS", label: "Sedang Dikerjakan" },
  { id: "QC",          label: "QC" },
  { id: "DONE",        label: "Selesai" },
  { id: "CANCELLED",   label: "Dibatalkan" },
];

// ?status= in the URL: "aktif" (friendly, used by the phone links) or a
// status code. Anything else = Semua.
function tabFromParam(value: string | null): Tab {
  if (!value) return "ALL";
  if (value.toLowerCase() === "aktif") return "ACTIVE";
  return STATUS_TABS.some((t) => t.id === value) ? (value as Tab) : "ALL";
}

function paramFromTab(tab: Tab): string | null {
  if (tab === "ALL") return null;
  return tab === "ACTIVE" ? "aktif" : tab;
}

const STATUS_LABEL: Record<WorkOrderStatus, string> = {
  OPEN: "Antrean", IN_PROGRESS: "Dikerjakan", QC: "QC", DONE: "Selesai", CANCELLED: "Dibatalkan",
};
const STATUS_COLOR: Record<WorkOrderStatus, string> = {
  OPEN: "#4a6d94", IN_PROGRESS: "var(--rust)", QC: "#8a6d3b", DONE: "#2e7d4f", CANCELLED: "var(--danger)",
};

// null (no Invoice yet) is deliberately treated the same as DRAFT --
// nothing has genuinely been billed to the customer at either point,
// even though a DRAFT invoice's own number is already locked in.
const PAYMENT_STATUS_LABEL: Record<string, string> = {
  DRAFT: "Belum Ditagih", ISSUED: "Belum Dibayar", PARTIALLY_PAID: "Sebagian",
  PAID: "Lunas", CANCELLED: "Dibatalkan",
};
const PAYMENT_STATUS_COLOR: Record<string, string> = {
  DRAFT: "var(--steel)", ISSUED: "var(--rust)", PARTIALLY_PAID: "var(--hazard-dark)",
  PAID: "#2e7d4f", CANCELLED: "var(--danger)",
};

function paymentStatusKey(status: InvoiceStatus | null): string {
  return status ?? "DRAFT";
}

function formatDate(value: string): string {
  return new Date(value).toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });
}

function ActiveJobsContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const forPhoto = searchParams.get("untuk") === "foto";
  const [rows, setRows] = useState<WorkOrderMasterListRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [statusFilter, setStatusFilter] = useState<Tab>(() => tabFromParam(searchParams.get("status")));
  const [search, setSearch] = useState("");
  const filters = filtersFromParams(searchParams);
  const filterKey = JSON.stringify(filters);
  const isFiltered = statusFilter !== "ALL" || !!search || activeFilterCount(filters) > 0;
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Only the newest request may fill the list: a slow answer for an old tab
  // or search must not overwrite a newer one.
  const requestSeq = useRef(0);

  const load = () => {
    const seq = ++requestSeq.current;
    setLoading(true); setFailed(false);
    workOrderMasterListApi.list({
      ...filterParams(filters),
      status: statusFilter === "ALL" ? undefined : statusFilter,
      search: search || undefined,
    })
      .then((data) => { if (seq === requestSeq.current) setRows(data); })
      .catch(() => { if (seq === requestSeq.current) { setRows([]); setFailed(true); } })
      .finally(() => { if (seq === requestSeq.current) setLoading(false); });
  };

  // The URL is the source: a link to this same page with another ?status=
  // (e.g. the bottom bar while already here) must switch the tab too.
  const statusParam = searchParams.get("status");
  useEffect(() => { setStatusFilter(tabFromParam(statusParam)); }, [statusParam]);

  const updateUrl = (change: (params: URLSearchParams) => void) => {
    const params = new URLSearchParams(searchParams.toString());
    change(params);
    const query = params.toString();
    router.replace(query ? `/dashboard/active-jobs?${query}` : "/dashboard/active-jobs", { scroll: false });
  };

  const chooseTab = (tab: Tab) => {
    setStatusFilter(tab);
    updateUrl((params) => {
      const value = paramFromTab(tab);
      if (value) params.set("status", value); else params.delete("status");
    });
  };

  const chooseFilters = (next: WorkOrderFilters) => updateUrl((params) => writeFilters(params, next));

  // Status and filter changes refetch immediately -- a tab click is already a
  // deliberate, single action. Search gets a real 400ms debounce --
  // this is server-side, per-keystroke traffic otherwise, same
  // reasoning already established for the invoice list and bank
  // statement import search boxes.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [statusFilter, filterKey]);
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(load, 400);
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const detailHref = (wo: WorkOrderMasterListRow) =>
    `/dashboard/work-order-detail?id=${wo.id}${forPhoto ? "#foto" : ""}`;

  return (
    <div>
      <div style={{ marginBottom: 24 }}>
        <h1 className="display jobs-title" style={{ fontSize: 30, marginBottom: 4, textTransform: "none" }}>
          {forPhoto ? "Foto ke Work Order" : "Daftar Work Order"}
        </h1>
        <p style={{ color: "var(--steel)", fontSize: 14 }}>
          {forPhoto
            ? "Pilih WO — foto langsung masuk ke WO itu."
            : `${rows.length} work order ${isFiltered ? "(terfilter)" : "tercatat"}`}
        </p>
      </div>

      <div className="jobs-toolbar">
        <div className="jobs-tabs" role="group" aria-label="Filter status">
          {STATUS_TABS.map((t) => (
            <button
              key={t.id} type="button" onClick={() => chooseTab(t.id)} aria-pressed={statusFilter === t.id}
              className={statusFilter === t.id ? "btn-rust" : "btn-ghost"} style={{ fontSize: 13, whiteSpace: "nowrap" }}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="jobs-search" style={{ position: "relative" }}>
          <Search size={15} style={{ position: "absolute", left: 12, top: 11, color: "var(--steel)" }} />
          <input
            className="input" style={{ paddingLeft: 34 }} type="search" enterKeyHint="search"
            placeholder="Cari nama, plat, atau no. WO…" aria-label="Cari work order"
            value={search} onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>

      <WorkOrderFilterBar filters={filters} onChange={chooseFilters} />

      <div className="card jobs-card" style={{ padding: 0, overflow: "hidden" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}>
            <Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} />
          </div>
        ) : rows.length === 0 ? (
          <div style={{ textAlign: "center", padding: 40, color: "var(--steel)" }}>
            <Wrench size={22} style={{ marginBottom: 10, opacity: 0.5 }} />
            <p style={{ fontSize: 14 }}>{failed ? "Gagal memuat work order. Periksa koneksi, lalu coba lagi." : "Tidak ada work order untuk filter ini."}</p>
          </div>
        ) : (
          <>
            <table className="data-table jobs-table">
              <thead>
                <tr>
                  <th>WO #</th><th>Tanggal</th><th>Pelanggan</th><th>Plat / Kendaraan</th>
                  <th>Mekanik</th><th>Status Pekerjaan</th><th>Status Pembayaran</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((wo) => {
                  const paymentKey = paymentStatusKey(wo.payment_status);
                  return (
                    <tr
                      key={wo.id}
                      onClick={() => router.push(detailHref(wo))}
                      style={{ cursor: "pointer" }}
                    >
                      <td className="mono" style={{ fontWeight: 600 }}>{wo.number}</td>
                      <td>{formatDate(wo.created_at)}</td>
                      <td style={{ fontWeight: 600 }}>{wo.customer_name}</td>
                      <td>
                        <span className="mono">{wo.vehicle_plate}</span>
                        <div style={{ fontSize: 12, color: "var(--steel)" }}>{wo.vehicle_model}</div>
                      </td>
                      <td>{wo.assigned_to_name ?? <span style={{ color: "var(--steel)" }}>—</span>}</td>
                      <td>
                        <span style={{ fontSize: 11.5, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: STATUS_COLOR[wo.status], whiteSpace: "nowrap" }}>
                          {STATUS_LABEL[wo.status]}
                        </span>
                      </td>
                      <td>
                        <span style={{ fontSize: 11.5, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: PAYMENT_STATUS_COLOR[paymentKey], whiteSpace: "nowrap" }}>
                          {PAYMENT_STATUS_LABEL[paymentKey]}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>

            {/* Phones: one card per WO. */}
            <ul className="jobs-cards">
              {rows.map((wo) => {
                const paymentKey = paymentStatusKey(wo.payment_status);
                return (
                  <li key={wo.id}>
                    <Link href={detailHref(wo)} className="jobs-row">
                      <span className="jobs-row-main">
                        <span className="jobs-row-top">
                          <span className="mono" style={{ fontWeight: 700 }}>WO #{wo.number}</span>
                          <span className="jobs-chip" style={{ background: STATUS_COLOR[wo.status] }}>{STATUS_LABEL[wo.status]}</span>
                          {wo.status === "QC" && <span className="jobs-ready">Siap ditutup</span>}
                        </span>
                        <span className="jobs-row-plate">
                          <span className="mono" style={{ fontWeight: 600 }}>{wo.vehicle_plate}</span>
                          {wo.vehicle_model && <span style={{ color: "var(--steel)" }}> · {wo.vehicle_model}</span>}
                        </span>
                        <span className="jobs-row-sub">
                          {wo.customer_name}
                          {" · "}
                          {wo.assigned_to_name ?? "Belum ada mekanik"}
                        </span>
                        <span className="jobs-row-meta">
                          <span className="jobs-chip jobs-chip--soft" style={{ color: PAYMENT_STATUS_COLOR[paymentKey] }}>{PAYMENT_STATUS_LABEL[paymentKey]}</span>
                          <span className={`jobs-photos${wo.photo_count ? "" : " jobs-photos--none"}`}>
                            <Camera size={13} aria-hidden="true" /> {wo.photo_count}
                            <span className="sr-only"> foto</span>
                          </span>
                          <span style={{ color: "var(--steel)" }}>{formatDate(wo.created_at)}</span>
                        </span>
                      </span>
                      {forPhoto
                        ? <span className="jobs-row-go"><Camera size={18} aria-hidden="true" /> Foto</span>
                        : <ChevronRight size={18} aria-hidden="true" style={{ color: "var(--steel)" }} />}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}

export default function ActiveJobsPage() {
  // useSearchParams needs a Suspense boundary in a static export.
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <ActiveJobsContent />
    </Suspense>
  );
}
