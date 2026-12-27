"use client";
// =============================================================================
// === frontend/components/customers/PriceGroupPicker.tsx ===
// =============================================================================
// 27 Dec 2026 — Golongan Harga of one customer: Reguler, or one of the shop's
// groups for this kind of customer. Shows nothing when the shop has no group
// for it. Only the owner chooses; staff see what is set.
import { PriceGroupSettings, REGULAR_NAME } from "@/lib/api/priceGroups";
import type { CustomerType } from "@/lib/api/service";

export default function PriceGroupPicker({ settings, customerType, value, onChange, disabled }: {
  settings: PriceGroupSettings | null;
  customerType: CustomerType;
  value: string | null;
  onChange: (id: string | null) => void;
  disabled?: boolean;
}) {
  const groups = (settings?.groups ?? []).filter(
    // A switched-off group stays visible for the customer who has it.
    (g) => g.customer_type === customerType && (g.is_active || g.id === value),
  );
  if (!settings || groups.length === 0) return null;
  const current = groups.find((g) => g.id === value) ?? null;
  const effective = current?.is_active ? current.name : REGULAR_NAME;

  if (!settings.can_edit) {
    return (
      <div>
        <div className="label">Golongan Harga</div>
        <div style={{ background: "var(--paper)", borderRadius: 6, padding: "9px 12px", fontSize: 14 }}>
          <strong>{current?.name ?? REGULAR_NAME}</strong>
          <span style={{ display: "block", fontSize: 12.5, color: "var(--steel)", marginTop: 2 }}>
            Hanya pemilik yang bisa memilih golongan lain.
          </span>
        </div>
      </div>
    );
  }

  const options = [{ id: null as string | null, name: REGULAR_NAME }, ...groups.map((g) => ({
    id: g.id as string | null, name: g.is_active ? g.name : `${g.name} (nonaktif)`,
  }))];
  const selected = current?.id ?? null;

  return (
    <div>
      <div className="label" id="price-group-label">Golongan Harga</div>
      <div role="radiogroup" aria-labelledby="price-group-label" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        {options.map((o) => {
          const on = o.id === selected;
          return (
            <label key={o.id ?? "reguler"} style={{
              flex: "1 1 140px", display: "flex", gap: 8, alignItems: "center", cursor: "pointer", fontWeight: 600, fontSize: 14,
              borderRadius: 6, padding: on ? "8px 11px" : "8.5px 11.5px", overflowWrap: "anywhere",
              border: on ? "2px solid var(--rust)" : "1px solid var(--line)",
              background: on ? "var(--rust-light)" : "transparent", color: on ? "var(--rust-dark)" : "var(--ink)",
            }}>
              <input type="radio" name="price_group" checked={on} disabled={disabled} onChange={() => onChange(o.id)}
                style={{ accentColor: "var(--rust)", width: 16, height: 16, margin: 0, flexShrink: 0 }} />
              {o.name}
            </label>
          );
        })}
      </div>
      <p style={{ fontSize: 12.5, color: "var(--steel)", marginTop: 6 }}>
        Semua mobil pelanggan ini memakai harga {effective}.
      </p>
    </div>
  );
}
