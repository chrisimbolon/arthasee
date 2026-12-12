"use client";
// =============================================================================
// === frontend/components/inventory/FitmentChips.tsx ===
// =============================================================================
// 12 Dec 2026 — "Cocok untuk kendaraan" as small green chips: "Toyota Avanza
// 2012–2021". Used by the parts list (first two, then "+N") and Penerimaan
// Barang (all). Shows nothing for an empty list; callers decide what to say.
import type { PartFitment } from "@/lib/api/service";
import { fitmentName, yearRangeText } from "@/lib/fitment";

export default function FitmentChips({ fitments, max }: { fitments: PartFitment[]; max?: number }) {
  if (fitments.length === 0) return null;
  const shown = max === undefined ? fitments : fitments.slice(0, max);
  const hidden = fitments.length - shown.length;
  return (
    <span style={{ display: "inline-flex", flexWrap: "wrap", gap: 4 }}>
      {shown.map((f, i) => {
        const years = yearRangeText(f.year_from, f.year_to);
        return (
          <span key={f.id ?? `legacy-${i}`} title={f.label} style={{
            background: "var(--workshop-lt)", color: "var(--workshop)", borderRadius: 4,
            padding: "2px 7px", fontSize: 12, whiteSpace: "nowrap",
          }}>
            {fitmentName(f.brand_label, f.model)}
            {years && <b className="mono" style={{ fontWeight: 600, marginLeft: 4 }}>{years}</b>}
          </span>
        );
      })}
      {hidden > 0 && (
        <span title={fitments.slice(shown.length).map((f) => f.label).join("\n")}
          style={{ fontSize: 12, color: "var(--steel)", padding: "2px 4px", whiteSpace: "nowrap" }}>
          +{hidden} lagi
        </span>
      )}
    </span>
  );
}
