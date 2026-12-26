"use client";
// =============================================================================
// === frontend/app/dashboard/supplier-invoice-detail/page.tsx ===
// Flat top-level page, matching invoice-detail's own real convention
// — NOT nested under dashboard/purchasing/, reached via ?id=.
// =============================================================================
import ReadinessBlockNotice from "@/components/readiness/ReadinessBlockNotice";
import Sheet, { SheetError, sheetErrorFrom, SheetErrorValue } from "@/components/ui/Sheet";
import { SupplierInvoice, supplierInvoicesApi } from "@/lib/api/purchasing";
import { ReadinessBlockedError, readinessBlockFromError } from "@/lib/readiness";
import { ArrowLeft, Loader2, Wallet } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

function toNumber(value: string): number {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : 0;
}

function formatRupiah(value: string): string {
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(toNumber(value));
}

export default function SupplierInvoiceDetailPage() {
  const searchParams = useSearchParams();
  const id = searchParams.get("id") ?? "";

  const [invoice, setInvoice] = useState<SupplierInvoice | null>(null);
  const [loading, setLoading] = useState(true);
  const [paying, setPaying] = useState(false);
  const [method, setMethod] = useState<"cash" | "bank_transfer">("bank_transfer");
  // 26 Dec 2026 (#74) — Bayar used to record the payment on the first tap.
  const [confirmPay, setConfirmPay] = useState(false);
  const [payError, setPayError] = useState<SheetErrorValue | null>(null);
  // 20 Sep 2026 — the readiness gate's own 409 (a shop that is not yet ready to
  // transact), shown with its real reason instead of a generic failure line.
  const [blocked, setBlocked] = useState<ReadinessBlockedError | null>(null);

  const load = () => {
    if (!id) { setLoading(false); return; }
    setLoading(true);
    supplierInvoicesApi.get(id).then(setInvoice).finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, [id]);

  const handlePay = async () => {
    if (paying) return;
    setPaying(true); setPayError(null); setBlocked(null);
    try {
      await supplierInvoicesApi.pay(id, method);
      setConfirmPay(false);
      load();
    } catch (err) {
      // 20 Sep 2026 — paying a supplier invoice is one of the six readiness-gated
      // actions. This used to discard the response entirely, so a shop that was
      // merely not ready saw "Gagal mencatat pembayaran." and assumed the app was
      // broken. The sheet shows the server's own reason; a gate 409 also gets the
      // shared notice on the page, with its "fix this" buttons.
      setPayError(sheetErrorFrom(err, "Pembayaran belum dapat dicatat."));
      setBlocked(readinessBlockFromError(err, "Pembayaran belum dapat dicatat."));
    } finally {
      setPaying(false);
    }
  };

  if (loading) {
    return (
      <div className="card" style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: 60, color: "var(--steel)" }}>
        <Loader2 size={20} style={{ animation: "spin 1s linear infinite" }} />
      </div>
    );
  }

  if (!invoice) {
    return (
      <div className="card" style={{ padding: 40, textAlign: "center", color: "var(--steel)", fontSize: 14 }}>
        Invoice supplier tidak ditemukan.
      </div>
    );
  }

  const isPaid = invoice.status === "PAID";
  const hasReturns = toNumber(invoice.returned_value) > 0;

  return (
    <div>
      <Link href="/dashboard/purchasing/supplier-invoices" style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13, color: "var(--steel)", marginBottom: 12, textDecoration: "none" }}>
        <ArrowLeft size={14} /> Kembali ke Invoice Supplier
      </Link>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", flexWrap: "wrap", gap: 12, marginBottom: 24 }}>
        <div>
          <h1 className="display" style={{ fontSize: 30, textTransform: "none" }}>{invoice.number}</h1>
          <p style={{ color: "var(--steel)", fontSize: 14, marginTop: 4 }}>{invoice.supplier_name}</p>
        </div>
        <div style={{ textAlign: "right" }}>
          <span className={`pill ${isPaid ? "ok" : "due"}`} style={{ marginBottom: 8, display: "inline-block" }}>
            {isPaid ? "Lunas" : "Belum Dibayar"}
          </span>
          {!isPaid && (
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <select className="input" style={{ width: 150 }} value={method} onChange={(e) => setMethod(e.target.value as "cash" | "bank_transfer")}>
                <option value="bank_transfer">Transfer Bank</option>
                <option value="cash">Tunai</option>
              </select>
              <button className="btn-rust" onClick={() => { setPayError(null); setConfirmPay(true); }} style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                <Wallet size={15} /> Bayar
              </button>
            </div>
          )}
        </div>
      </div>

      {blocked && <ReadinessBlockNotice blocked={blocked} />}

      <div className="card">
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(160px, 1fr))", gap: 16 }}>
          <div>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>Jumlah</div>
            <div className="mono" style={{ fontSize: 20, fontWeight: 700 }}>{formatRupiah(invoice.amount)}</div>
          </div>
          {hasReturns && (
            <>
              <div>
                <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>Diretur</div>
                <div className="mono" style={{ fontSize: 20, fontWeight: 700 }}>− {formatRupiah(invoice.returned_value)}</div>
              </div>
              <div>
                <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>{isPaid ? "Sisa" : "Harus Dibayar"}</div>
                <div className="mono" style={{ fontSize: 20, fontWeight: 700 }}>{formatRupiah(invoice.balance_due)}</div>
              </div>
            </>
          )}
          <div>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>Tanggal Invoice</div>
            <div style={{ fontSize: 13 }}>{new Date(invoice.invoice_date).toLocaleDateString("id-ID")}</div>
          </div>
          <div>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>Jatuh Tempo</div>
            <div style={{ fontSize: 13 }}>{invoice.due_date ? new Date(invoice.due_date).toLocaleDateString("id-ID") : "—"}</div>
          </div>
          <div>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>No. Invoice Supplier</div>
            <div style={{ fontSize: 13 }}>{invoice.supplier_invoice_number || "—"}</div>
          </div>
          <div>
            <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 4 }}>GRN Terkait</div>
            <div style={{ fontSize: 13 }}>{invoice.goods_received_notes.length > 0 ? `${invoice.goods_received_notes.length} GRN` : "—"}</div>
          </div>
        </div>
        {invoice.notes && (
          <div style={{ marginTop: 16, paddingTop: 16, borderTop: "1px solid var(--line)", fontSize: 13, color: "var(--steel)" }}>
            {invoice.notes}
          </div>
        )}
      </div>

      {confirmPay && (
        <Sheet
          busy={paying} onClose={() => setConfirmPay(false)}
          title={<>Bayar invoice <span className="mono">{invoice.number}</span>?</>}
        >
          <dl className="sheet-facts">
            <div><dt>Supplier</dt><dd>{invoice.supplier_name}</dd></div>
            {hasReturns && (
              <div><dt>Diretur</dt><dd className="mono">{formatRupiah(invoice.returned_value)} dari {formatRupiah(invoice.amount)}</dd></div>
            )}
            <div><dt>Dibayar</dt><dd className="mono" style={{ fontWeight: 600 }}>{formatRupiah(invoice.balance_due)}</dd></div>
            <div><dt>Metode</dt><dd>{method === "cash" ? "Tunai" : "Transfer Bank"}</dd></div>
          </dl>
          <p className="sheet-note">Pembayaran langsung masuk ke pembukuan dan invoice menjadi Lunas.</p>
          <SheetError error={payError} />
          <div className="sheet-actions">
            <button type="button" className="btn-rust sheet-btn" onClick={handlePay} disabled={paying}>
              {paying && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
              Ya, bayar
            </button>
          </div>
          <button type="button" className="sheet-cancel" onClick={() => setConfirmPay(false)} disabled={paying}>Batal</button>
        </Sheet>
      )}
    </div>
  );
}
