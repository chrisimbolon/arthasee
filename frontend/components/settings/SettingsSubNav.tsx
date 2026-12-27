"use client";
// =============================================================================
// === frontend/components/settings/SettingsSubNav.tsx ===
// =============================================================================
// 8 Oct 2026 — Pengaturan Periode Akuntansi. Before this, /dashboard/settings/
// only ever had one real page (Pengaturan Bengkel), so there was nothing to
// switch between — adding a second settings destination is the reason this
// now needs its own nav, same pattern AccountingSubNav already established
// for /dashboard/accounting's own several pages.
import Link from "next/link";
import { usePathname } from "next/navigation";

const SUBNAV = [
  { href: "/dashboard/settings/organization", label: "Profil Bengkel" },
  { href: "/dashboard/settings/accounting-period", label: "Periode Akuntansi" },
  // 12 Dec 2026 — the number for each stock-alert tier (Stok Perlu Diisi).
  { href: "/dashboard/settings/stock-alerts", label: "Peringatan Stok" },
  // 27 Dec 2026 — special prices per kind of customer.
  { href: "/dashboard/settings/price-groups", label: "Golongan Harga" },
  // Daftar Jasa (Phase 21, Task 21.3) left Pengaturan on 11 Dec 2026: it is
  // now the "Jasa" tab of Spare Parts & Jasa (/dashboard/inventory?tab=jasa).
  // Its old route redirects there.
];

export default function SettingsSubNav() {
  const pathname = usePathname();

  return (
    // .subnav-row: scrolls sideways when the tabs don't fit (phones).
    <div className="subnav-row" style={{ display: "flex", gap: 20, marginBottom: 24, borderBottom: "1px solid var(--line)" }}>
      {SUBNAV.map((item) => {
        const active = pathname === item.href;
        return (
          <Link
            key={item.href}
            href={item.href}
            // 11 Dec 2026 — colours, hover and the selected underline come
            // from .subnav-tab in globals.css; only layout stays inline.
            className="subnav-tab"
            aria-current={active ? "page" : undefined}
            style={{ fontSize: 13.5, padding: "0 2px 10px", marginBottom: -1 }}
          >
            {item.label}
          </Link>
        );
      })}
    </div>
  );
}
