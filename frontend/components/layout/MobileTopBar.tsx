"use client";
// =============================================================================
// === frontend/components/layout/MobileTopBar.tsx ===
// =============================================================================
// 14 Dec 2026 — phones (< 700 px): a slim bar with the shop's name and today's
// date. The avatar opens the full menu (same as "Lainnya" in the bottom bar),
// so the account and Keluar are reachable from the top too.
import { useAuth } from "@/context/AuthContext";
import Link from "next/link";
import BrandMark from "./BrandMark";
import { initials } from "./Sidebar";

const DATE_FMT = new Intl.DateTimeFormat("id-ID", { weekday: "long", day: "numeric", month: "short" });

export default function MobileTopBar({ onOpenMenu, menuOpen }: { onOpenMenu: () => void; menuOpen: boolean }) {
  const { user, organization } = useAuth();
  return (
    <header className="m-top">
      <Link href="/dashboard" aria-label="Ringkasan" className="m-top-brand"><BrandMark size={30} /></Link>
      <div className="m-top-title">
        <div className="m-top-org">{organization?.name ?? "Arthasee"}</div>
        <div className="m-top-date">{DATE_FMT.format(new Date())}</div>
      </div>
      <button
        type="button" className="m-top-avatar" onClick={onOpenMenu}
        aria-label="Buka menu akun" aria-haspopup="dialog" aria-expanded={menuOpen}
      >
        <span className="m-top-avatar-dot" aria-hidden="true">{initials(user?.full_name)}</span>
      </button>
    </header>
  );
}
