"use client";
// =============================================================================
// === frontend/components/layout/NavDrawer.tsx ===
// =============================================================================
// 14 Dec 2026 — the full menu sliding in from the left, over the page.
// Opened by "Lainnya" / the avatar on phones, and by » on the icon rail when
// the window is too narrow for the full sidebar (Oppo N5 open, iPad).
//
// Behaves like a proper dialog: Escape or a tap on the dimmed page closes it,
// focus moves into it and back to the button that opened it, Tab stays
// inside, and the page behind doesn't scroll. AppShell closes it on every
// page change.
import { useAuth } from "@/context/AuthContext";
import { LogOut, Settings, X } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";
import { isNavActive, isSettingsActive, NAV, NAV_GROUPS, SETTINGS_HREF } from "./nav";
import { NavBadge, useBadgeCounts } from "./Sidebar";

const FOCUSABLE = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';

export default function NavDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = usePathname();
  const { user, organization, logout } = useAuth();
  const counts = useBadgeCounts();
  const panelRef = useRef<HTMLDivElement>(null);
  // Read through a ref so a new onClose on re-render (badges refreshing)
  // never re-runs the open effect and yanks focus back to the close button.
  const onCloseRef = useRef(onClose);
  useEffect(() => { onCloseRef.current = onClose; }, [onClose]);

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    // 15 Dec 2026 — focus the panel itself, not the close button: iOS Safari
    // drew a focus ring round the ✕ every time the menu opened (Chris's
    // iPhone 8 Plus). Screen readers still land inside the menu.
    panelRef.current?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); onCloseRef.current(); return; }
      if (e.key !== "Tab" || !panelRef.current) return;
      const items = Array.from(panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (items.length === 0) return;
      const first = items[0];
      const last = items[items.length - 1];
      const atStart = document.activeElement === first || document.activeElement === panelRef.current;
      if (e.shiftKey && atStart) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      // Back to the button that opened it, if it is still on the page.
      if (opener && document.contains(opener)) opener.focus();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div className="drawer-root">
      <div className="drawer-scrim" onClick={onClose} aria-hidden="true" />
      <div ref={panelRef} className="drawer-panel" role="dialog" aria-modal="true" aria-label="Menu" tabIndex={-1}>
        <div className="drawer-head">
          <Image
            src="/Logo-teks-dark.png" alt="Arthasee" width={132} height={44}
            style={{ width: "132px", height: "auto" }}
          />
          <button type="button" className="drawer-close" onClick={onClose} aria-label="Tutup menu">
            <X size={22} aria-hidden="true" />
          </button>
        </div>

        {organization?.name && (
          <div className="sb-org" style={{ margin: "0 14px 6px" }}>
            <div className="sb-org-label">Bengkel Aktif</div>
            <div className="sb-org-name">{organization.name}</div>
          </div>
        )}

        <nav className="drawer-nav" aria-label="Menu lengkap">
          {NAV_GROUPS.map((group) => (
            <div key={group} className="drawer-group">
              <div className="drawer-group-label">{group}</div>
              {NAV.filter((n) => n.group === group).map((item) => {
                const active = isNavActive(item, pathname);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href} href={item.href} onClick={onClose}
                    className="nav-item drawer-item" aria-current={active ? "page" : undefined}
                  >
                    <Icon size={20} aria-hidden="true" />
                    <span className="sb-label">{item.label}</span>
                    {item.badge && <NavBadge kind={item.badge} count={counts[item.badge]} />}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="drawer-foot">
          <div className="drawer-user">
            <div style={{ fontSize: 13.5, fontWeight: 600, overflowWrap: "anywhere" }}>{user?.full_name}</div>
            <div style={{ fontSize: 12, color: "var(--steel)", overflowWrap: "anywhere" }}>{user?.email}</div>
          </div>
          <div style={{ display: "flex", gap: 6 }}>
            <Link
              href={SETTINGS_HREF} onClick={onClose} className="nav-item drawer-item" style={{ flex: 1 }}
              aria-current={isSettingsActive(pathname) ? "page" : undefined}
            >
              <Settings size={19} aria-hidden="true" /> <span className="sb-label">Pengaturan</span>
            </Link>
            <button type="button" className="drawer-logout" onClick={logout}>
              <LogOut size={18} aria-hidden="true" /> Keluar
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
