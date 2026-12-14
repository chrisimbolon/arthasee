// =============================================================================
// === frontend/components/dashboard/QuickActions.tsx ===
// =============================================================================
// 14 Dec 2026 — three big buttons at the top of Ringkasan on phones only
// (hidden from 700 px up by .rk-quick in globals.css): the things Pak Made
// reaches for first. "Foto ke WO" from the design joins in the next phase,
// together with the phone WO page it needs.
import { Activity, Plus, Search } from "lucide-react";
import Link from "next/link";

export default function QuickActions() {
  return (
    <nav className="rk-quick" aria-label="Aksi cepat">
      {/* Payments are recorded on the invoice — Penjualan lists them. */}
      <Link href="/dashboard/invoices" className="rk-quick-btn rk-quick-btn--primary">
        <Plus size={21} strokeWidth={2.2} aria-hidden="true" />
        Catat Bayar
      </Link>
      <Link href="/dashboard/active-jobs" className="rk-quick-btn">
        <Activity size={21} aria-hidden="true" />
        WO Aktif
      </Link>
      <Link href="/dashboard/customers" className="rk-quick-btn">
        <Search size={21} aria-hidden="true" />
        Cari Kendaraan
      </Link>
    </nav>
  );
}
