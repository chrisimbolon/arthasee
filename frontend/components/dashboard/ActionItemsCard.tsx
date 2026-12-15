"use client";
// =============================================================================
// === frontend/components/dashboard/ActionItemsCard.tsx ===
// =============================================================================
// 14 Dec 2026 — "Perlu tindakan Anda" on Ringkasan (agreed with Pak Made: he
// wants to ACT from his phone, not only look). Lists what is waiting for the
// owner — estimates to approve, WOs in QC ready to close — each with its
// button. Renders nothing when nothing is waiting, so most days the page
// stays calm.
//
// Every button asks once more in a small sheet before anything happens
// (agreed: one stray tap must never approve or close). The sheet shows what
// is about to happen and offers "Lihat detail" for the full page. The actual
// work goes through the existing endpoints, so every rule there still holds
// (readiness gate, QC-only close, mechanic required, open accounting
// period); their messages are shown as-is in the sheet.
import { useActionItems } from "@/components/layout/ActionItemsContext";
import { PendingEstimateItem, ReadyWorkOrderItem } from "@/lib/api/actionItems";
import { estimatesApi } from "@/lib/api/estimates";
import { workOrdersApi } from "@/lib/api/workorders";
import { readinessBlockFromError } from "@/lib/readiness";
import { AlertTriangle, CheckCircle2, ChevronRight, Loader2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

function formatRupiah(value: string | number): string {
  const n = typeof value === "string" ? parseFloat(value) : value;
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(Number.isFinite(n) ? n : 0);
}

// The shop's own calendar date, from the phone — never the server's clock
// (the server runs in UTC; at 06.00 WIB it is still yesterday there).
function localISODate(d = new Date()): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function errorText(err: unknown, headline: string): { headline: string; lines: string[] } {
  const gate = readinessBlockFromError(err, headline);
  if (gate) return { headline: gate.headline, lines: gate.blocks.map((b) => b.message) };
  const apiMessage = (err as { response?: { data?: { message?: string } } } | null)?.response?.data?.message;
  return { headline, lines: [apiMessage || "Coba lagi sebentar, atau buka halaman detailnya."] };
}

type Pending =
  | { kind: "estimate"; item: PendingEstimateItem }
  | { kind: "work_order"; item: ReadyWorkOrderItem };

interface Done { text: string; href?: string; linkText?: string }

export default function ActionItemsCard() {
  const { data, refresh } = useActionItems();
  const [pending, setPending] = useState<Pending | null>(null);
  const [done, setDone] = useState<Done | null>(null);

  useEffect(() => {
    if (!done) return;
    const t = window.setTimeout(() => setDone(null), 8000);
    return () => window.clearTimeout(t);
  }, [done]);

  const estimates = data?.estimates_pending;
  const orders = data?.work_orders_ready;
  const total = data?.total ?? 0;

  if (!data || (total === 0 && !done)) return null;

  const moreEstimates = (estimates?.count ?? 0) - (estimates?.results.length ?? 0);
  const moreOrders = (orders?.count ?? 0) - (orders?.results.length ?? 0);

  return (
    <section className="card rk-actions" aria-labelledby="rk-actions-title">
      <div className="rk-actions-head">
        <h2 id="rk-actions-title" className="rk-eyebrow" style={{ color: "var(--rust-dark)" }}>Perlu tindakan Anda</h2>
        {total > 0 && <span className="nav-badge nav-badge--actions" style={{ marginLeft: 0 }}>{total > 99 ? "99+" : total}</span>}
      </div>

      {done && (
        <div className="rk-actions-done" role="status">
          <CheckCircle2 size={16} aria-hidden="true" style={{ marginTop: 2 }} />
          <span style={{ flex: 1, minWidth: 0 }}>
            {done.text}{" "}
            {done.href && <Link href={done.href} style={{ color: "var(--workshop)", fontWeight: 600, whiteSpace: "nowrap" }}>{done.linkText ?? "Buka"} →</Link>}
          </span>
        </div>
      )}

      <div className="rk-actions-list">
        {estimates?.results.map((e) => (
          <div key={`e-${e.id}`} className="rk-actions-row">
            <Link href={`/dashboard/estimate-detail?id=${e.id}`} className="rk-actions-text">
              <span className="rk-actions-title">Setujui estimasi <span className="mono">#{e.number}</span></span>
              <span className="rk-actions-sub mono">{e.vehicle_plate} · {formatRupiah(e.total)}</span>
              <span className="rk-actions-sub">{[e.vehicle_model, e.customer_name].filter(Boolean).join(" · ")}</span>
            </Link>
            <button type="button" className="btn-rust rk-actions-btn" onClick={() => setPending({ kind: "estimate", item: e })}>
              Setujui
            </button>
          </div>
        ))}
        {orders?.results.map((o) => (
          <div key={`w-${o.id}`} className="rk-actions-row">
            <Link href={`/dashboard/work-order-detail?id=${o.id}`} className="rk-actions-text">
              <span className="rk-actions-title">WO siap ditutup <span className="mono">#{o.number}</span></span>
              <span className="rk-actions-sub mono">{o.vehicle_plate}</span>
              <span className="rk-actions-sub">
                {o.assigned_to_name ? `Mekanik: ${o.assigned_to_name}` : "Belum ada mekanik penanggung jawab"}
              </span>
            </Link>
            {o.can_close ? (
              <button type="button" className="btn-ghost rk-actions-btn" onClick={() => setPending({ kind: "work_order", item: o })}>
                Tutup WO
              </button>
            ) : (
              // The backend refuses to close a WO without a mechanic — send
              // Made to the page where he can set one.
              <Link href={`/dashboard/work-order-detail?id=${o.id}`} className="btn-ghost rk-actions-btn">
                Atur mekanik
              </Link>
            )}
          </div>
        ))}
      </div>

      {(moreEstimates > 0 || moreOrders > 0) && (
        <p className="rk-actions-more">
          {moreEstimates > 0 && <>+{moreEstimates} estimasi lain menunggu. </>}
          {moreOrders > 0 && (
            <Link href="/dashboard/active-jobs" style={{ color: "var(--rust)", fontWeight: 600 }}>
              +{moreOrders} WO lain siap ditutup →
            </Link>
          )}
        </p>
      )}

      {pending && (
        <ConfirmSheet
          pending={pending}
          onCancel={() => setPending(null)}
          onDone={(result) => {
            setPending(null);
            setDone(result);
            void refresh(true);
          }}
        />
      )}
    </section>
  );
}

function ConfirmSheet({ pending, onCancel, onDone }: {
  pending: Pending;
  onCancel: () => void;
  onDone: (result: Done) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ headline: string; lines: string[] } | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const busyRef = useRef(false);
  const cancelRef = useRef(onCancel);
  useEffect(() => { cancelRef.current = onCancel; }, [onCancel]);

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    // Focus lands on the sheet itself, never on the confirm button (a held
    // Enter from the button that opened it must not confirm), and not on a
    // button either — iOS Safari would draw a focus ring round it.
    panelRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busyRef.current) { e.preventDefault(); cancelRef.current(); return; }
      if (e.key !== "Tab" || !panelRef.current) return;
      const items = Array.from(panelRef.current.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'));
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const atStart = document.activeElement === first || document.activeElement === panelRef.current;
      if (e.shiftKey && atStart) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      if (opener && document.contains(opener)) opener.focus();
    };
  }, []);

  const isEstimate = pending.kind === "estimate";
  const item = pending.item;
  const detailHref = isEstimate
    ? `/dashboard/estimate-detail?id=${item.id}`
    : `/dashboard/work-order-detail?id=${item.id}`;

  const run = async () => {
    if (busyRef.current) return;   // a double tap must not send twice
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      if (pending.kind === "estimate") {
        const estimate = await estimatesApi.approve(pending.item.id);
        onDone({
          text: `Estimasi #${pending.item.number} disetujui — Work Order sudah dibuat.`,
          href: estimate?.work_order ? `/dashboard/work-order-detail?id=${estimate.work_order}` : undefined,
          linkText: "Buka WO",
        });
      } else {
        await workOrdersApi.close(pending.item.id, localISODate());
        onDone({
          text: `WO #${pending.item.number} ditutup dan masuk riwayat servis.`,
          href: `/dashboard/vehicle-detail?id=${pending.item.vehicle_id}`,
          linkText: "Riwayat",
        });
      }
    } catch (err) {
      setError(errorText(err, isEstimate ? "Estimasi belum dapat disetujui." : "Work order belum dapat ditutup."));
      busyRef.current = false;
      setBusy(false);
    }
  };

  const zeroEstimate = pending.kind === "estimate" && Number(pending.item.total) === 0;

  return (
    <div className="sheet-root">
      <div className="sheet-scrim" onClick={() => { if (!busyRef.current) onCancel(); }} aria-hidden="true" />
      <div ref={panelRef} className="sheet-panel" role="dialog" aria-modal="true" aria-labelledby="sheet-title" tabIndex={-1}>
        <div className="sheet-grip" aria-hidden="true" />
        <h3 id="sheet-title" className="sheet-title">
          {isEstimate ? <>Setujui estimasi <span className="mono">#{item.number}</span>?</> : <>Tutup WO <span className="mono">#{item.number}</span>?</>}
        </h3>

        <dl className="sheet-facts">
          <div><dt>Kendaraan</dt><dd><span className="mono">{item.vehicle_plate}</span>{item.vehicle_model ? ` · ${item.vehicle_model}` : ""}</dd></div>
          <div><dt>Pelanggan</dt><dd>{item.customer_name || "—"}</dd></div>
          {pending.kind === "estimate" ? (
            <div><dt>Total</dt><dd className="mono" style={{ fontWeight: 600 }}>{formatRupiah(pending.item.total)} <span style={{ color: "var(--steel)", fontWeight: 400 }}>· {pending.item.line_count} item</span></dd></div>
          ) : (
            <>
              <div><dt>Mekanik</dt><dd>{pending.item.assigned_to_name ?? "—"}</dd></div>
              <div><dt>Tanggal servis</dt><dd>Hari ini</dd></div>
            </>
          )}
        </dl>

        <p className="sheet-note">
          {isEstimate
            ? "Estimasi menjadi Work Order, dan part di dalamnya langsung keluar dari stok."
            : "WO dikunci menjadi riwayat servis kendaraan dan tidak bisa diubah lagi."}
        </p>
        {zeroEstimate && (
          <p className="sheet-warn"><AlertTriangle size={15} aria-hidden="true" /> Estimasi ini belum punya item (Rp 0).</p>
        )}

        {error && (
          <div className="sheet-error" role="alert">
            <strong>{error.headline}</strong>
            {error.lines.map((l, i) => <div key={i}>{l}</div>)}
          </div>
        )}

        <div className="sheet-actions">
          <Link href={detailHref} className="btn-ghost sheet-btn" aria-disabled={busy} tabIndex={busy ? -1 : undefined}>
            Lihat detail <ChevronRight size={16} aria-hidden="true" />
          </Link>
          <button type="button" className="btn-rust sheet-btn" onClick={run} disabled={busy}>
            {busy && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
            {isEstimate ? "Ya, setujui" : "Ya, tutup WO"}
          </button>
        </div>
        <button type="button" className="sheet-cancel" onClick={onCancel} disabled={busy}>Batal</button>
      </div>
    </div>
  );
}
