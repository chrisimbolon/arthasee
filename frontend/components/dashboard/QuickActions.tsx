// =============================================================================
// === frontend/components/dashboard/QuickActions.tsx ===
// =============================================================================
// 14 Dec 2026 — three big buttons at the top of Ringkasan on phones only
// (hidden from 700 px up by .rk-quick in globals.css): the things Pak Made
// reaches for first.
// 15 Dec 2026 (Phase 3) — "Foto ke WO" takes the third place, as in the
// agreed design (Cari Kendaraan was its stand-in): pick an active WO, land
// on its photos. WO Aktif now opens the list on the Aktif tab.
import { Activity, Camera, Plus } from "lucide-react";
import Link from "next/link";

export default function QuickActions() {
  return (
    <nav className="rk-quick" aria-label="Aksi cepat">
      {/* Payments are recorded on the invoice. 15 Dec 2026 (Phase 4): opens
          the unpaid invoices; tapping one opens its payment form. */}
      <Link href="/dashboard/invoices?status=belum-lunas&untuk=bayar" className="rk-quick-btn rk-quick-btn--primary">
        <Plus size={21} strokeWidth={2.2} aria-hidden="true" />
        Catat Bayar
      </Link>
      <Link href="/dashboard/active-jobs?status=aktif" className="rk-quick-btn">
        <Activity size={21} aria-hidden="true" />
        WO Aktif
      </Link>
      <Link href="/dashboard/active-jobs?status=aktif&untuk=foto" className="rk-quick-btn">
        <Camera size={21} aria-hidden="true" />
        Foto ke WO
      </Link>
    </nav>
  );
}
