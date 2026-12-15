"use client";
// =============================================================================
// === frontend/components/layout/MobileBottomBar.tsx ===
// =============================================================================
// 14 Dec 2026 — phones (< 700 px): Ringkasan · Work Order · Kas · Lainnya,
// one thumb away (agreed with Pak Made — his top three are the overview, the
// work orders and the money). "Lainnya" opens the full menu (NavDrawer).
//
// Hidden while the owner is typing in a form: on a phone the keyboard pushes
// a fixed bar up over the Simpan button. We hide it when a text field has
// focus, and show it again when focus leaves.
import { MoreHorizontal, Wallet } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { isNavActive, KAS_HARIAN_HREF, NAV, normalizePath } from "./nav";
import { NavBadge, useBadgeCounts } from "./Sidebar";

const NON_TYPING_INPUTS = new Set(["button", "checkbox", "radio", "range", "color", "file", "submit", "reset", "image"]);

function isTypingTarget(el: Element | null): boolean {
  if (!el) return false;
  if (el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement) return true;
  if (el instanceof HTMLInputElement) return !NON_TYPING_INPUTS.has(el.type);
  return el instanceof HTMLElement && el.isContentEditable;
}

function useTyping(): boolean {
  const [typing, setTyping] = useState(false);
  useEffect(() => {
    const update = () => setTyping(isTypingTarget(document.activeElement));
    // focusout fires before focus lands on the next field; check after it.
    const onOut = () => window.setTimeout(update, 0);
    document.addEventListener("focusin", update);
    document.addEventListener("focusout", onOut);
    return () => {
      document.removeEventListener("focusin", update);
      document.removeEventListener("focusout", onOut);
    };
  }, []);
  return typing;
}

const HOME = NAV.find((n) => n.href === "/dashboard")!;
const WORK = NAV.find((n) => n.href === "/dashboard/active-jobs")!;
// 15 Dec 2026 — on the phone, Work Order opens the Aktif tab (the cars in
// the shop now); the full history is one tap away on Semua.
const WORK_PHONE_HREF = "/dashboard/active-jobs?status=aktif";

export default function MobileBottomBar({ onOpenMenu, menuOpen }: { onOpenMenu: () => void; menuOpen: boolean }) {
  const pathname = usePathname();
  const counts = useBadgeCounts();
  const typing = useTyping();
  const kasActive = normalizePath(pathname) === KAS_HARIAN_HREF;

  const tabs = [
    { item: HOME, href: HOME.href, label: HOME.label, active: isNavActive(HOME, pathname), Icon: HOME.icon },
    { item: WORK, href: WORK_PHONE_HREF, label: WORK.short ?? WORK.label, active: isNavActive(WORK, pathname), Icon: WORK.icon },
  ];

  return (
    <nav className={`m-bottom${typing ? " m-bottom--hidden" : ""}`} aria-label="Menu cepat">
      {tabs.map(({ item, href, label, active, Icon }) => (
        <Link key={item.href} href={href} className="m-tab" aria-current={active ? "page" : undefined}>
          <span className="m-tab-icon">
            <Icon size={22} aria-hidden="true" />
            {item.badge && <NavBadge kind={item.badge} count={counts[item.badge]} compact />}
          </span>
          {label}
        </Link>
      ))}
      <Link href={KAS_HARIAN_HREF} className="m-tab" aria-current={kasActive ? "page" : undefined}>
        <span className="m-tab-icon"><Wallet size={22} aria-hidden="true" /></span>
        Kas
      </Link>
      <button
        type="button" className="m-tab" onClick={onOpenMenu}
        aria-haspopup="dialog" aria-expanded={menuOpen}
      >
        <span className="m-tab-icon">
          <MoreHorizontal size={22} aria-hidden="true" />
          {/* Stok Perlu Diisi lives inside Lainnya — a small dot says so. */}
          {counts.restock > 0 && <span className="m-tab-dot" aria-hidden="true" />}
        </span>
        Lainnya
      </button>
    </nav>
  );
}
