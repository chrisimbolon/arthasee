"use client";
// =============================================================================
// === frontend/components/layout/Sidebar.tsx ===
// =============================================================================
import { useAuth } from "@/context/AuthContext";
import { organizationsApi } from "@/lib/api/organizations";
import { Activity, Briefcase, Calculator, Calendar, LayoutDashboard, LogOut, Mail, Package, Phone, Receipt, Settings, ShoppingCart, TrendingUp, Users, Wrench } from "lucide-react";
// import { Activity, Briefcase, Car, LayoutDashboard, LogOut, Mail, Package, Phone, Settings, Users, Wrench } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const NAV = [
  { href: "/dashboard",           icon: LayoutDashboard, label: "Ringkasan" },
  { href: "/dashboard/active-jobs", icon: Activity,       label: "Daftar Work Order" },
  { href: "/dashboard/appointments", icon: Calendar,      label: "Janji Temu" },  
  // 12 Dec 2026 — Pelanggan and Kendaraan are one page (Pak Made's request).
  { href: "/dashboard/customers", icon: Users,            label: "Pelanggan & Kendaraan" },
  // 11 Dec 2026 — "Spare Parts & Fluids" became "Spare Parts & Jasa": the page
  // now holds Daftar Jasa as a second tab (Made looked for jasa here).
  { href: "/dashboard/inventory", icon: Package,          label: "Spare Parts & Jasa" },
  { href: "/dashboard/purchasing/suppliers", icon: ShoppingCart, label: "Pembelian" },
  // 15 Sep 2026 -- real, previously-missing global invoice list.
  // Top-level, not nested under Akuntansi -- Made's own confirmed
  // reasoning: sales/invoicing is a primary daily front-desk
  // operation in a real workshop, same operational-screen treatment
  // Akuntansi's own comment above already establishes for financial
  // reporting, not an occasional admin task.
  { href: "/dashboard/invoices",  icon: Receipt,          label: "Penjualan" },    
  { href: "/dashboard/leads",     icon: Phone,            label: "Leads" },
  { href: "/dashboard/contracts", icon: Briefcase,        label: "Kontrak" },
  { href: "/dashboard/mechanics", icon: Wrench,           label: "Mekanik" },
   // Task 4.2 — points at /reports for now, the only page built so
  // far; /accounts and /journal are queued as separate, later
  // deliveries per Chris's own "step by step" call. Placed here,
  // not grouped with Pengaturan below — financial reporting is a
  // real operational screen someone checks regularly, not an
  // occasional admin task.
  { href: "/dashboard/accounting/reports", icon: Calculator, label: "Akuntansi" },
  { href: "/dashboard/analytics",          icon: TrendingUp, label: "Pertumbuhan" },  

  // D1, 6 Aug — Made's own confirmed answer: a real, day-to-day
  // operational feature (an official letter registry), not an
  // occasional admin task like Pengaturan below — belongs in the
  // main nav, not the account section.
  { href: "/dashboard/letters",   icon: Mail,             label: "Surat Masuk/Keluar" },
];

// 12 Dec 2026 — pages that keep a nav item selected besides its own route.
const ALSO_ACTIVE: Record<string, string[]> = {
  "/dashboard/customers": ["/dashboard/vehicles", "/dashboard/customer-detail", "/dashboard/vehicle-detail"],
};

export default function Sidebar() {
  const pathname = usePathname();
  const { user, logout } = useAuth();
  const [orgName, setOrgName] = useState<string | null>(null);

  useEffect(() => {
    organizationsApi.mine().then((res) => {
      if (res) setOrgName(res.organization.name);
    });
  }, []);

  // 11 Dec 2026 — selected on every Pengaturan page (Periode Akuntansi too),
  // not only on Profil Bengkel.
  const settingsActive = pathname.startsWith("/dashboard/settings/");

  return (
    // 12 Dec 2026 — 240 -> 256 px so "Pelanggan & Kendaraan" (bold when
    // selected, ~162 px) fits on one line; nothing else depends on the width.
    <aside style={{ width: 256, flexShrink: 0, minHeight: "100vh", background: "var(--paper-3)", borderRight: "1px solid var(--line)", display: "flex", flexDirection: "column", padding: "22px 16px" }}>
        <div
          style={{
          display: "flex",
          alignItems: "center",
          padding: "0 8px",
          marginBottom: 28,
          }}
        >
        <Image
            src="/Logo-teks-dark.png"
            alt="Arthasee"
            width={150}
            height={40}
            priority
            style={{
              width: "150px",
              height: "auto",
            }}
        />
      </div>      

      {orgName && (
        <div style={{ padding: "10px 12px", background: "var(--paper)", borderRadius: 6, marginBottom: 20 }}>
          <div style={{ fontSize: 10.5, color: "var(--steel)", textTransform: "uppercase", letterSpacing: "0.04em", marginBottom: 2 }}>Bengkel Aktif</div>
          <div style={{ fontSize: 13.5, fontWeight: 600 }}>{orgName}</div>
        </div>
      )}

      <nav style={{ flex: 1, display: "flex", flexDirection: "column", gap: 2 }}>
        {NAV.map((item) => {
          // Every other nav item maps to exactly one page, so exact
          // match is correct and stays unchanged. Accounting is the
          // first section with multiple pages under one nav entry
          // (/reports now, /accounts and /journal later) — without
          // this, visiting those future pages would show NO nav item
          // as active at all. Scoped to this one item specifically,
          // not a blanket startsWith() for everyone, since I can't
          // verify every other existing page doesn't rely on the
          // exact-match quirk in some way not visible here.
          // 11 Dec 2026 — /dashboard/inventory joins the sections whose
          // sub-pages keep their item selected (Stock Opname lives under it).
          // Same result as before for Akuntansi and Pembelian.
          const sectionPrefix = ["/dashboard/accounting", "/dashboard/purchasing", "/dashboard/inventory"]
            .find((prefix) => item.href.startsWith(prefix));
          // 12 Dec 2026 — Pelanggan & Kendaraan stays selected on the
          // customer and vehicle detail pages (and the old vehicles route).
          const alsoActive = ALSO_ACTIVE[item.href] ?? [];
          const active = sectionPrefix
            ? pathname === sectionPrefix || pathname.startsWith(`${sectionPrefix}/`)
            : pathname === item.href || alsoActive.includes(pathname);
          const Icon = item.icon;
          return (
            // 11 Dec 2026 — hover + selected colours come from .nav-item in
            // globals.css; inline colours here used to block :hover entirely.
            <Link key={item.href} href={item.href}
              className="nav-item" aria-current={active ? "page" : undefined}
              style={{ display: "flex", alignItems: "center", gap: 10, padding: "9px 12px", borderRadius: 6, fontSize: 14 }}>
              <Icon size={17} />
              {item.label}
            </Link>
          );
        })}
      </nav>

      <div style={{ borderTop: "1px solid var(--line)", paddingTop: 14, marginTop: 14 }}>
        <Link href="/dashboard/settings/organization"
          className="nav-item" aria-current={settingsActive ? "page" : undefined}
          style={{ display: "flex", alignItems: "center", gap: 10, padding: "9px 12px", borderRadius: 6, fontSize: 13.5, marginBottom: 10 }}>
          <Settings size={16} /> Pengaturan Bengkel
        </Link>
        <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 2 }}>{user?.full_name}</div>
        <div style={{ fontSize: 12, color: "var(--steel)", marginBottom: 10 }}>{user?.email}</div>
        <button onClick={logout} className="btn-ghost" style={{ width: "100%", justifyContent: "center", display: "flex", alignItems: "center", gap: 7, fontSize: 13 }}>
          <LogOut size={14} /> Keluar
        </button>
      </div>
    </aside>
  );
}
