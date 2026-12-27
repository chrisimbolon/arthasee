"use client";
// =============================================================================
// === frontend/components/inventory/GroupPriceFields.tsx ===
// =============================================================================
// 27 Dec 2026 — a part's own price per price group (Golongan Harga), under
// Harga Jual in the part form. Empty = follows Reguler. Shows the profit per
// group next to it, and warns when a price is not above HPP. Shows nothing
// when the shop has no groups. Saved by the parent (partsApi.setGroupPrices).
import RupiahInput, { formatRupiahInput, toRupiahValue } from "@/components/form/RupiahInput";
import { PriceGroupSettings } from "@/lib/api/priceGroups";

export type GroupPriceDraft = Record<string, string>; // price group id -> canonical rupiah, "" = Reguler

export function groupPriceDraft(saved: Record<string, string> | undefined): GroupPriceDraft {
  return Object.fromEntries(Object.entries(saved ?? {}).map(([id, price]) => [id, toRupiahValue(price)]));
}

/** Only what differs from what is saved; {} = nothing to save. */
export function changedGroupPrices(draft: GroupPriceDraft, saved: Record<string, string> | undefined): Record<string, number | null> {
  const before = groupPriceDraft(saved);
  const changed: Record<string, number | null> = {};
  for (const id of new Set([...Object.keys(draft), ...Object.keys(before)])) {
    const now = draft[id] ?? "";
    const old = before[id] ?? "";
    if (now === "" ? old !== "" : old === "" || Number(now) !== Number(old)) changed[id] = now === "" ? null : Number(now);
  }
  return changed;
}

export default function GroupPriceFields({ settings, regular, cost, draft, onChange, disabled }: {
  settings: PriceGroupSettings | null;
  regular: string;       // Harga Jual as typed now
  cost: number;          // HPP, 0 = not known yet
  draft: GroupPriceDraft;
  onChange: (draft: GroupPriceDraft) => void;
  disabled?: boolean;
}) {
  const groups = (settings?.groups ?? []).filter((g) => g.is_active);
  if (!settings || groups.length === 0) return null;

  const priceOf = (id: string) => Number(draft[id] || regular) || 0;
  const tooLow = cost > 0 ? groups.filter((g) => draft[g.id] && Number(draft[g.id]) <= cost).map((g) => g.name) : [];

  return (
    <fieldset style={{ border: "1px solid var(--line)", borderRadius: 6, padding: "10px 12px 12px", margin: "0 0 14px" }}>
      <legend className="label" style={{ padding: "0 6px", margin: 0 }}>Harga per golongan</legend>
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {groups.map((g) => {
          const gain = priceOf(g.id) - cost;
          return (
            <div key={g.id} style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "4px 10px" }}>
              <label htmlFor={`group-price-${g.id}`} style={{ flex: "1 1 90px", fontSize: 14, fontWeight: 600, overflowWrap: "anywhere" }}>{g.name}</label>
              <RupiahInput
                id={`group-price-${g.id}`} style={{ flex: "0 1 170px", minWidth: 130 }}
                value={draft[g.id] ?? ""} disabled={disabled || !settings.can_edit}
                placeholder={regular ? formatRupiahInput(regular) : "ikut Reguler"}
                onChange={(v) => onChange({ ...draft, [g.id]: v })}
              />
              <span className="mono" style={{
                flex: "0 0 150px", textAlign: "right", fontSize: 12.5,
                color: cost > 0 && gain <= 0 ? "var(--danger)" : "var(--steel)",
              }}>
                {cost > 0 && priceOf(g.id) > 0
                  ? `${gain < 0 ? "rugi" : "untung"} ${Math.abs(gain).toLocaleString("id-ID", { maximumFractionDigits: 0 })} (${((gain / priceOf(g.id)) * 100).toFixed(1).replace(".", ",")}%)`
                  : ""}
              </span>
            </div>
          );
        })}
      </div>
      <p style={{ fontSize: 12, color: "var(--steel)", marginTop: 10 }}>
        {settings.can_edit
          ? "Kosongkan kalau harganya sama dengan Harga Jual (Reguler)."
          : "Hanya pemilik yang bisa mengubah harga golongan. Yang kosong sama dengan Harga Jual (Reguler)."}
      </p>
      {tooLow.length > 0 && (
        <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginTop: 10 }}>
          Harga {tooLow.join(", ")} tidak di atas HPP — bengkel tidak untung dari part ini.
        </div>
      )}
    </fieldset>
  );
}
