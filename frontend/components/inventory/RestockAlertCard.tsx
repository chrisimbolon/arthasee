"use client";
// =============================================================================
// === frontend/components/inventory/RestockAlertCard.tsx ===
// =============================================================================
// 12 Dec 2026 — "Stok Perlu Diisi" on Ringkasan, from Made's notes: an
// Alternator at 0, kanvas rem / master rem / wiper at 2 left, oli / filter oli
// / coolant / lampu at 5 left. Shows the most urgent parts (the backend sends
// them out-of-stock first, then Mahal, Sedang, Cepat Habis, Atur sendiri) and
// links to the full filtered list in Spare Parts. Renders nothing when no part
// needs restocking, or if the request fails — it never blocks Ringkasan.
import { partsApi, RestockAlerts } from "@/lib/api/service";
import {
  formatQty, STOCK_ALERT_CHIP, STOCK_ALERT_LABELS, stockAlertState, thresholdLabel,
} from "@/lib/stockAlerts";
import { AlertTriangle } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

const SHOWN = 5;

export default function RestockAlertCard() {
  const [data, setData] = useState<RestockAlerts | null>(null);

  useEffect(() => {
    partsApi.restockAlerts().then(setData).catch(() => setData(null));
  }, []);

  if (!data || data.count === 0) return null;

  const shown = data.results.slice(0, SHOWN);
  const more = data.count - shown.length;

  return (
    <section className="card" aria-labelledby="restock-alerts-title" style={{ borderColor: "var(--hazard)", marginBottom: 32 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 16, flexWrap: "wrap", marginBottom: 12 }}>
        <div>
          <h2 id="restock-alerts-title" style={{ fontSize: 16, fontWeight: 700, display: "flex", alignItems: "center", gap: 8, color: "var(--hazard-ink)" }}>
            <AlertTriangle size={16} /> Stok Perlu Diisi
          </h2>
          <p style={{ fontSize: 12.5, color: "var(--steel)", marginTop: 4 }}>
            {data.count} part di bawah batas peringatannya
            {data.out_of_stock_count > 0 && <> — {data.out_of_stock_count} sudah habis, paling atas</>}.
          </p>
        </div>
        <Link href="/dashboard/inventory?stok=perlu-diisi" style={{ fontSize: 13, fontWeight: 600, color: "var(--rust)" }}>
          Lihat semua di Spare Parts →
        </Link>
      </div>

      <div style={{ overflowX: "auto" }}>
        <table className="data-table" style={{ minWidth: 520 }}>
          <thead>
            <tr>
              <th scope="col" style={{ width: "36%" }}>Part</th>
              <th scope="col" style={{ width: "20%" }}>Tingkat</th>
              <th scope="col" style={{ width: "16%", textAlign: "right" }}>Stok</th>
              <th scope="col" style={{ width: "14%", textAlign: "right" }}>Batas</th>
              <th scope="col" style={{ width: "14%" }}>Status</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((p) => {
              const out = stockAlertState(p) === "out";
              return (
                <tr key={p.id}>
                  <td style={{ fontWeight: 600 }}>{p.name}</td>
                  <td>
                    <span style={{
                      ...STOCK_ALERT_CHIP[p.stock_alert_level],
                      borderRadius: 99, padding: "3px 10px", fontSize: 12, fontWeight: 600, whiteSpace: "nowrap",
                    }}>
                      {STOCK_ALERT_LABELS[p.stock_alert_level] ?? p.stock_alert_level}
                    </span>
                  </td>
                  <td className="mono" style={{ textAlign: "right", fontWeight: 600, whiteSpace: "nowrap", color: out ? "var(--danger)" : "var(--ink)" }}>
                    {formatQty(p.current_stock)} {p.unit}
                  </td>
                  <td className="mono" style={{ textAlign: "right", color: "var(--steel)", whiteSpace: "nowrap" }}>
                    {thresholdLabel(p.alert_threshold)}
                  </td>
                  <td>
                    <span style={{
                      borderRadius: 4, padding: "3px 8px", fontSize: 11.5, fontWeight: 700, letterSpacing: "0.03em",
                      background: out ? "var(--danger-light)" : "var(--hazard-light)",
                      color: out ? "var(--danger)" : "var(--hazard-ink)",
                    }}>
                      {out ? "HABIS" : "MENIPIS"}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 12 }}>
        {more > 0 && <>+{more} lagi. </>}
        Batas tiap tingkat diatur di{" "}
        <Link href="/dashboard/settings/stock-alerts" style={{ color: "var(--rust)" }}>Pengaturan → Peringatan Stok</Link>.
      </p>
    </section>
  );
}
