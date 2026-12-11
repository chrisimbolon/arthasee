"use client";
// =============================================================================
// === frontend/components/purchasing/PurchasingSubNav.tsx ===
// =============================================================================
import Link from "next/link";
import { usePathname } from "next/navigation";

const SUBNAV = [
  { href: "/dashboard/purchasing/suppliers",             label: "Supplier" },
  { href: "/dashboard/purchasing/purchase-orders",       label: "Purchase Order" },
  { href: "/dashboard/purchasing/goods-received",        label: "Penerimaan Barang" },
  // Made's own confirmed exception, 25 Aug meeting — HARIAN/
  // MINGGUAN parts skip PurchaseOrder -> GoodsReceivedNote entirely.
  // Placed right after Penerimaan Barang — a real, lighter sibling
  // to that receiving flow, not the formal PO-backed one.
  { href: "/dashboard/purchasing/quick-purchases",       label: "Pembelian Cepat" },
  { href: "/dashboard/purchasing/supplier-invoices",     label: "Invoice Supplier" },
  { href: "/dashboard/purchasing/purchase-returns",      label: "Retur Pembelian" },
  { href: "/dashboard/purchasing/supplier-reliability",  label: "Reliabilitas Supplier" },
];

export default function PurchasingSubNav() {
  const pathname = usePathname();

  return (
    <div style={{ display: "flex", gap: 20, marginBottom: 24, borderBottom: "1px solid var(--line)" }}>
      {SUBNAV.map((item) => {
        // startsWith, not exact match — any future detail page under
        // one of these sections should still show its own tab as
        // active, same prefix-matching reasoning the Sidebar itself
        // already uses for "Akuntansi".
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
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
