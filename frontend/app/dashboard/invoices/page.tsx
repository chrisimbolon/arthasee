"use client";
// =============================================================================
// === frontend/app/dashboard/invoices/page.tsx ===
// =============================================================================
// 15 Sep 2026 — new page, no prior version existed. The real,
// previously-missing global invoice list — every other real invoice-
// facing surface in this app only ever shows ONE invoice at a time
// (Riwayat Servis on vehicle-detail, a Work Order's own linked
// invoice). Mirrors customers/page.tsx's own real conventions
// (header, filter buttons, search input, data-table, row-click
// navigation via useRouter) as closely as the two features' real
// differences allow — the one real departure is that filtering here
// is SERVER-SIDE (invoicesApi.list()'s own status/overdue/search
// params), not client-side, since a shop-wide invoice list is a
// real, potentially large dataset unlike the small per-org customer
// list that page filters in the browser.
//
// 15 Dec 2026 ("uang di HP", Phase 4) -- the table is unchanged; added:
//   - "Belum Lunas" tab (Diterbitkan + Dibayar Sebagian, ?status=UNPAID on
//     the API). The tab lives in the URL, so Back from an invoice returns
//     to it.
//   - Phones: one card per invoice, Sisa Tagihan in large type.
//   - ?untuk=bayar -- "Catat Bayar" from Ringkasan / Kas: pick an invoice,
//     land on its payment form already open (invoice-detail ...#bayar).
import { Invoice, InvoiceStatus, invoicesApi } from "@/lib/api/invoicing";
import { AlertTriangle, ChevronRight, Loader2, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

type Tab = "ALL" | "UNPAID" | InvoiceStatus;

const STATUS_TABS: { id: Tab; label: string }[] = [
  { id: "ALL", label: "Semua" },
  { id: "UNPAID", label: "Belum Lunas" },
  { id: "DRAFT", label: "Draf" },
  { id: "ISSUED", label: "Diterbitkan" },
  { id: "PARTIALLY_PAID", label: "Dibayar Sebagian" },
  { id: "PAID", label: "Lunas" },
  { id: "CANCELLED", label: "Dibatalkan" },
];

// ?status= in the URL: "belum-lunas" (friendly, used by the phone links)
// or a status code. Anything else = Semua.
function tabFromParam(value: string | null): Tab {
  if (!value) return "ALL";
  if (value.toLowerCase() === "belum-lunas") return "UNPAID";
  return STATUS_TABS.some((t) => t.id === value) ? (value as Tab) : "ALL";
}

function paramFromTab(tab: Tab): string | null {
  if (tab === "ALL") return null;
  return tab === "UNPAID" ? "belum-lunas" : tab;
}

const STATUS_LABEL: Record<InvoiceStatus, string> = {
  DRAFT: "Draf", ISSUED: "Diterbitkan", PARTIALLY_PAID: "Dibayar Sebagian", PAID: "Lunas", CANCELLED: "Dibatalkan",
};
const STATUS_COLOR: Record<InvoiceStatus, string> = {
  DRAFT: "var(--steel)", ISSUED: "var(--rust)", PARTIALLY_PAID: "var(--hazard-dark)", PAID: "#2e7d4f", CANCELLED: "var(--danger)",
};

function money(v: string | number) {
  return `Rp ${Number(v).toLocaleString("id-ID")}`;
}

function shortDate(iso: string) {
  return new Date(iso).toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });
}

const PAYABLE: InvoiceStatus[] = ["ISSUED", "PARTIALLY_PAID"];

function InvoicesContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const forPayment = searchParams.get("untuk") === "bayar";
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState<Tab>(() => tabFromParam(searchParams.get("status")));
  const [overdueOnly, setOverdueOnly] = useState(false);
  const [search, setSearch] = useState("");
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Only the newest request may fill the list (a slow answer for an old
  // tab or search must not overwrite a newer one).
  const requestSeq = useRef(0);

  const load = () => {
    const seq = ++requestSeq.current;
    setLoading(true);
    invoicesApi.list({
      status: statusFilter === "ALL" ? undefined : statusFilter,
      overdue: overdueOnly || undefined,
      search: search || undefined,
    })
      .then((rows) => { if (seq === requestSeq.current) setInvoices(rows); })
      .finally(() => { if (seq === requestSeq.current) setLoading(false); });
  };

  // The URL is the source: a link to this page with another ?status= must
  // switch the tab too.
  const statusParam = searchParams.get("status");
  useEffect(() => { setStatusFilter(tabFromParam(statusParam)); }, [statusParam]);

  const chooseTab = (tab: Tab) => {
    setStatusFilter(tab);
    const params = new URLSearchParams(searchParams.toString());
    const value = paramFromTab(tab);
    if (value) params.set("status", value); else params.delete("status");
    const query = params.toString();
    router.replace(query ? `/dashboard/invoices?${query}` : "/dashboard/invoices", { scroll: false });
  };

  // status/overdue changes refetch immediately — no debounce needed,
  // a button click is already a deliberate, single action.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [statusFilter, overdueOnly]);

  // search is real, server-side per-keystroke traffic if left
  // undebounced — a short, real 400ms debounce here, matching the
  // real cost difference from customers/page.tsx's own client-side
  // (free) filtering.
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(load, 400);
    return () => { if (debounceRef.current) clearTimeout(debounceRef.current); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  // In "Catat Bayar" mode a payable invoice opens with its payment form.
  const detailHref = (inv: Invoice) =>
    `/dashboard/invoice-detail?id=${inv.id}${forPayment && PAYABLE.includes(inv.status) ? "#bayar" : ""}`;

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 24 }}>
        <div>
          <h1 className="display jobs-title" style={{ fontSize: 30, marginBottom: 4, textTransform: "none" }}>
            {forPayment ? "Catat Pembayaran" : "Penjualan"}
          </h1>
          <p style={{ color: "var(--steel)", fontSize: 14 }}>
            {forPayment
              ? "Pilih invoice yang dibayar — formulir pembayaran langsung terbuka."
              : `${invoices.length} invoice ${statusFilter !== "ALL" || overdueOnly ? "(terfilter)" : "tercatat"}`}
          </p>
        </div>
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
          <button
            type="button" onClick={() => setOverdueOnly((prev) => !prev)} aria-pressed={overdueOnly}
            className={overdueOnly ? "btn-rust" : "btn-ghost"}
            style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}
          >
            <AlertTriangle size={14} /> Telat Bayar
          </button>
        </div>
        <div className="jobs-search" style={{ position: "relative" }}>
          <Search size={15} style={{ position: "absolute", left: 12, top: 11, color: "var(--steel)" }} />
          <input
            className="input" style={{ paddingLeft: 34 }} type="search" enterKeyHint="search"
            placeholder="Cari nama, plat, atau no. invoice…" aria-label="Cari invoice"
            value={search} onChange={(e) => setSearch(e.target.value)}
          />
        </div>
      </div>

      <div className="card" style={{ padding: 0, overflow: "hidden" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}>
            <Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} />
          </div>
        ) : (
          <>
            <table className="data-table jobs-table">
              <thead>
                <tr>
                  <th>No. Invoice</th><th>Tanggal</th><th>Pelanggan</th><th>Plat</th>
                  <th>Status</th><th style={{ textAlign: "right" }}>Total</th>
                  <th style={{ textAlign: "right" }}>Sisa Tagihan</th>
                </tr>
              </thead>
              <tbody>
                {invoices.map((inv) => (
                  <tr
                    key={inv.id}
                    onClick={() => router.push(detailHref(inv))}
                    style={{ cursor: "pointer" }}
                  >
                    <td className="mono">{inv.number}</td>
                    <td>{shortDate(inv.created_at)}</td>
                    <td style={{ fontWeight: 600 }}>{inv.customer_name_snapshot}</td>
                    <td className="mono">{inv.license_plate_snapshot}</td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <span style={{ fontSize: 11, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: STATUS_COLOR[inv.status], whiteSpace: "nowrap" }}>
                          {STATUS_LABEL[inv.status]}
                        </span>
                        {inv.is_overdue && (
                          <span style={{ fontSize: 11, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: "#fff", background: "var(--danger)", whiteSpace: "nowrap" }}>
                            Telat Bayar
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="mono" style={{ textAlign: "right" }}>{money(inv.total)}</td>
                    <td className="mono" style={{ textAlign: "right" }}>{money(inv.balance_due)}</td>
                  </tr>
                ))}
                {invoices.length === 0 && (
                  <tr><td colSpan={7} style={{ textAlign: "center", padding: 32, color: "var(--steel)" }}>
                    Belum ada invoice untuk filter ini.
                  </td></tr>
                )}
              </tbody>
            </table>

            {/* Phones: one card per invoice. */}
            <ul className="jobs-cards">
              {invoices.map((inv) => {
                const payable = PAYABLE.includes(inv.status);
                return (
                  <li key={inv.id}>
                    <Link href={detailHref(inv)} className="jobs-row">
                      <span className="jobs-row-main">
                        <span className="jobs-row-top">
                          <span className="mono" style={{ fontWeight: 700, fontSize: 13 }}>{inv.number}</span>
                          <span className="jobs-chip" style={{ background: STATUS_COLOR[inv.status] }}>{STATUS_LABEL[inv.status]}</span>
                          {inv.is_overdue && <span className="jobs-chip" style={{ background: "var(--danger)" }}>Telat Bayar</span>}
                        </span>
                        <span className="jobs-row-plate">
                          <span style={{ fontWeight: 600 }}>{inv.customer_name_snapshot}</span>
                          <span className="mono" style={{ color: "var(--steel)" }}> · {inv.license_plate_snapshot}</span>
                        </span>
                        <span className="jobs-row-meta">
                          <span style={{ color: "var(--steel)" }}>{shortDate(inv.created_at)}</span>
                          <span style={{ color: "var(--steel)" }}>Total <span className="mono">{money(inv.total)}</span></span>
                        </span>
                      </span>
                      <span className="inv-row-due">
                        {payable ? (
                          <>
                            <span className="inv-row-due-label">Sisa</span>
                            <span className="mono inv-row-due-amount">{money(inv.balance_due)}</span>
                            {forPayment && <span className="jobs-row-go" style={{ marginTop: 6 }}><Plus size={15} aria-hidden="true" /> Bayar</span>}
                          </>
                        ) : (
                          <ChevronRight size={18} aria-hidden="true" style={{ color: "var(--steel)" }} />
                        )}
                      </span>
                    </Link>
                  </li>
                );
              })}
              {invoices.length === 0 && (
                <li style={{ textAlign: "center", padding: 32, color: "var(--steel)", fontSize: 14 }}>
                  {forPayment ? "Tidak ada invoice yang menunggu pembayaran." : "Belum ada invoice untuk filter ini."}
                </li>
              )}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}

export default function InvoicesPage() {
  // useSearchParams needs a Suspense boundary in a static export.
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <InvoicesContent />
    </Suspense>
  );
}
