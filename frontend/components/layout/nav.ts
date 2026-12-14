// =============================================================================
// === frontend/components/layout/nav.ts ===
// =============================================================================
// 14 Dec 2026 — the owner menu, in one place. Used by the sidebar (full and
// icon rail), the phone drawer and the phone bottom bar, so an item added here
// shows up everywhere at once. The history of each entry (who asked for it,
// and why it sits where it does) used to live next to the list in
// Sidebar.tsx; it is kept here, shortened.
import {
  Activity, Briefcase, Calculator, Calendar, LayoutDashboard, LucideIcon, Mail, Package,
  Phone, Receipt, ShoppingCart, TrendingUp, Users, Wrench,
} from "lucide-react";

// Which count a nav item shows as a badge (see lib/api/actionItems.ts).
//   "actions" — estimates waiting for approval + WOs ready to close (rust)
//   "restock" — parts under their alert level (hazard)
// Only things that wait for the owner get a badge (agreed 14 Dec).
export type BadgeKey = "actions" | "restock";

export interface NavItem {
  href: string;
  icon: LucideIcon;
  label: string;
  // Shorter label for tight spots (the phone bottom bar).
  short?: string;
  badge?: BadgeKey;
  // Drawer section on phones.
  group: "Harian" | "Data" | "Uang & Dagang" | "Lainnya";
  // Sub-pages that keep this item selected.
  prefix?: string;
  alsoActive?: string[];
}

export const NAV: NavItem[] = [
  { href: "/dashboard", icon: LayoutDashboard, label: "Ringkasan", group: "Harian" },
  // The badge counts things to do, not every open WO (14 Dec, with Made).
  { href: "/dashboard/active-jobs", icon: Activity, label: "Daftar Work Order", short: "Work Order", badge: "actions", group: "Harian",
    alsoActive: ["/dashboard/work-order-detail", "/dashboard/estimate-detail"] },
  { href: "/dashboard/appointments", icon: Calendar, label: "Janji Temu", group: "Harian" },
  // 12 Dec 2026 — Pelanggan and Kendaraan are one page (Pak Made's request).
  { href: "/dashboard/customers", icon: Users, label: "Pelanggan & Kendaraan", group: "Data",
    alsoActive: ["/dashboard/vehicles", "/dashboard/customer-detail", "/dashboard/vehicle-detail"] },
  // 11 Dec 2026 — "Spare Parts & Jasa": Daftar Jasa is its second tab; Stock
  // Opname lives under it.
  { href: "/dashboard/inventory", icon: Package, label: "Spare Parts & Jasa", badge: "restock", group: "Data",
    prefix: "/dashboard/inventory" },
  { href: "/dashboard/purchasing/suppliers", icon: ShoppingCart, label: "Pembelian", group: "Uang & Dagang",
    prefix: "/dashboard/purchasing",
    alsoActive: ["/dashboard/purchase-order-detail", "/dashboard/goods-received-detail", "/dashboard/supplier-invoice-detail"] },
  // 15 Sep 2026 — invoicing is a daily front-desk job, so top level.
  { href: "/dashboard/invoices", icon: Receipt, label: "Penjualan", group: "Uang & Dagang",
    alsoActive: ["/dashboard/invoice-detail"] },
  // Task 4.2 — financial reporting is a screen someone checks regularly,
  // so it sits in the main menu, not with Pengaturan.
  { href: "/dashboard/accounting/reports", icon: Calculator, label: "Akuntansi", group: "Uang & Dagang",
    prefix: "/dashboard/accounting" },
  { href: "/dashboard/leads", icon: Phone, label: "Leads", group: "Lainnya" },
  { href: "/dashboard/contracts", icon: Briefcase, label: "Kontrak", group: "Lainnya",
    alsoActive: ["/dashboard/contract-detail", "/dashboard/contract-import-review"] },
  { href: "/dashboard/mechanics", icon: Wrench, label: "Mekanik", group: "Lainnya" },
  { href: "/dashboard/analytics", icon: TrendingUp, label: "Pertumbuhan", group: "Lainnya" },
  // D1, 6 Aug — the official letter registry is day-to-day work.
  { href: "/dashboard/letters", icon: Mail, label: "Surat Masuk/Keluar", group: "Lainnya" },
];

export const NAV_GROUPS: NavItem["group"][] = ["Harian", "Data", "Uang & Dagang", "Lainnya"];

export const SETTINGS_HREF = "/dashboard/settings/organization";
export const KAS_HARIAN_HREF = "/dashboard/accounting/kas-harian";

// Static export serves every page as /path/ (trailingSlash off still lets
// Caddy add one), so compare without it.
export function normalizePath(pathname: string | null): string {
  if (!pathname) return "/";
  return pathname.length > 1 && pathname.endsWith("/") ? pathname.slice(0, -1) : pathname;
}

export function isNavActive(item: NavItem, rawPathname: string | null): boolean {
  const pathname = normalizePath(rawPathname);
  if (pathname === item.href) return true;
  if (item.prefix && (pathname === item.prefix || pathname.startsWith(`${item.prefix}/`))) return true;
  return (item.alsoActive ?? []).includes(pathname);
}

export function isSettingsActive(rawPathname: string | null): boolean {
  return normalizePath(rawPathname).startsWith("/dashboard/settings");
}
