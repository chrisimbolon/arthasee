"use client";
// 27 Dec 2026 — "Pekerjaan sebelumnya belum beres": what stops a vehicle from
// starting a new job, and how to finish it (lib/api/unpaidJobs.ts).
//   UnpaidJobsSheet   after the server refused; the owner can allow it here
//   UnpaidJobsNotice  on the vehicle page, before anyone taps
import Sheet, { SheetError, sheetErrorFrom, SheetErrorValue } from "@/components/ui/Sheet";
import { unpaidJobHref, UnpaidJobItem, unpaidJobsApi, UnpaidJobsPage, UnpaidJobsReport } from "@/lib/api/unpaidJobs";
import { formatDateID } from "@/lib/format";
import { AlertTriangle, Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

function rupiah(value: string | null): string {
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(Number(value ?? 0));
}

const BUTTON: Record<UnpaidJobItem["kind"], string> = {
  UNBILLED: "Buat Invoice", DRAFT: "Buka Draf", UNPAID: "Catat Bayar", NOT_DUE: "Buka Invoice",
};

function describe(item: UnpaidJobItem): string {
  switch (item.kind) {
    case "UNBILLED": return "Belum dibuatkan invoice";
    case "DRAFT":    return "Invoice masih draf, belum diterbitkan";
    case "NOT_DUE":  return `Sisa ${rupiah(item.amount)}, jatuh tempo ${formatDateID(item.due_date)}`;
    default:         return `Belum lunas, sisa ${rupiah(item.amount)}${item.due_date ? `, lewat jatuh tempo ${formatDateID(item.due_date)}` : ""}`;
  }
}

function Items({ items, showPlate = false, onOpen }: { items: UnpaidJobItem[]; showPlate?: boolean; onOpen?: () => void }) {
  return (
    <ul className="unpaid-items">
      {items.map((item) => (
        <li key={item.invoice_id ?? item.service_record_id}>
          <div style={{ minWidth: 0 }}>
            <div className="mono" style={{ fontSize: 13, fontWeight: 600, overflowWrap: "anywhere" }}>
              {showPlate ? item.vehicle_plate : item.work_order_number ? `WO #${item.work_order_number}` : item.invoice_number}
              <span style={{ fontWeight: 400, color: "var(--steel)" }}> · {formatDateID(item.service_date)}</span>
            </div>
            <div style={{ fontSize: 13.5 }}>{describe(item)}</div>
          </div>
          <Link href={unpaidJobHref(item)} className="btn-ghost unpaid-button" onClick={onOpen}>{BUTTON[item.kind]}</Link>
        </li>
      ))}
    </ul>
  );
}

export function UnpaidJobsSheet({ report, action, onAllow, onClose }: {
  report: UnpaidJobsReport;
  /** What the owner's button does, e.g. "buat estimasi". */
  action: string;
  /** Tries again with the reason. Throws when it fails; the sheet shows why. */
  onAllow: (reason: string) => Promise<void>;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<SheetErrorValue | null>(null);
  const blocking = report.items.filter((item) => item.kind !== "NOT_DUE");

  const allow = async () => {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      await onAllow(reason.trim());
    } catch (err) {
      setError(sheetErrorFrom(err, "Belum bisa dilanjutkan."));
      setBusy(false);
    }
  };

  return (
    <Sheet busy={busy} onClose={onClose} title="Pekerjaan sebelumnya belum beres">
      <Items items={blocking} onOpen={onClose} />
      <p className="sheet-note">
        {report.must_bill
          ? "Buat dan terbitkan invoice-nya dulu. Kendaraan ini bisa dikerjakan lagi setelah lunas."
          : report.can_override
          ? "Kendaraan ini bisa dikerjakan lagi setelah lunas. Sebagai pemilik, Anda juga bisa mengizinkannya sekarang."
          : "Kendaraan ini bisa dikerjakan lagi setelah lunas, atau setelah diizinkan oleh pemilik bengkel."}
      </p>
      {report.can_override && (
        <label style={{ display: "block", marginTop: 14 }}>
          <span className="label">Alasan diizinkan</span>
          <textarea
            className="input" rows={2} value={reason} disabled={busy} onChange={(e) => setReason(e.target.value)}
            placeholder="mis. langganan lama, bayar tanggal 5"
          />
        </label>
      )}
      <SheetError error={error} />
      {report.can_override && (
        <div className="sheet-actions">
          <button type="button" className="btn-rust sheet-btn" onClick={allow} disabled={busy || !reason.trim()}>
            {busy && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
            Izinkan &amp; {action}
          </button>
        </div>
      )}
      <button type="button" className="sheet-cancel" onClick={onClose} disabled={busy}>Tutup</button>
    </Sheet>
  );
}

export function UnpaidJobsNotice({ vehicleId }: { vehicleId: string }) {
  const [page, setPage] = useState<UnpaidJobsPage | null>(null);
  // Only a heads-up: the server checks again when a job is started.
  useEffect(() => {
    let current = true;
    unpaidJobsApi.get(vehicleId).then((data) => { if (current) setPage(data); }).catch(() => {});
    return () => { current = false; };
  }, [vehicleId]);
  if (!page) return null;

  const { items, other_vehicles: others, past_overrides: past } = page;
  if (items.length === 0 && others.length === 0 && past.length === 0) return null;
  return (
    <div className="card" style={{ marginBottom: 24, borderColor: page.blocked ? "var(--danger)" : undefined }}>
      {items.length > 0 && (
        <>
          <h2 className="unpaid-title" style={{ color: page.blocked ? "var(--danger)" : undefined }}>
            <AlertTriangle size={16} aria-hidden="true" />
            {page.blocked ? "Belum bisa buat estimasi atau work order baru" : "Ada tagihan yang belum jatuh tempo"}
          </h2>
          <Items items={items} />
        </>
      )}
      {others.length > 0 && (
        <>
          <h2 className="unpaid-title" style={{ marginTop: items.length > 0 ? 18 : 0 }}>Kendaraan lain milik pelanggan ini</h2>
          <Items items={others} showPlate />
        </>
      )}
      {past.length > 0 && (
        <details style={{ marginTop: items.length + others.length > 0 ? 14 : 0, fontSize: 13 }}>
          <summary style={{ cursor: "pointer", color: "var(--steel)", fontWeight: 600 }}>Pernah diizinkan pemilik ({past.length})</summary>
          {past.map((row, i) => (
            <p key={i} style={{ margin: "8px 0 0", overflowWrap: "anywhere" }}>
              {formatDateID(row.date)} · {row.allowed_by ?? "—"}: “{row.reason}” (sisa {rupiah(row.amount)}, {row.invoices}
              {row.estimate_number ? `, EST #${row.estimate_number}` : row.work_order_number ? `, WO #${row.work_order_number}` : ""})
            </p>
          ))}
        </details>
      )}
    </div>
  );
}
