"use client";
// =============================================================================
// === frontend/components/layout/Sidebar.tsx ===
// =============================================================================
// 14 Dec 2026 — "Arthasee di HP": the sidebar now has two looks.
//   full — 256 px with labels (laptop, or when the owner expands it)
//   rail — 72 px icons only, name on hover/focus (collapsed laptop, Oppo N5
//          open, iPad)
// AppShell decides which one, from the window width and the owner's choice.
// Phones (< 700 px) don't show this at all — they get MobileTopBar +
// MobileBottomBar, and NavDrawer for the full menu.
//
// The menu itself lives in ./nav.ts (shared with the drawer and bottom bar).
// Earlier history of this file: 12 Dec 2026 — width 240 → 256 so "Pelanggan &
// Kendaraan" fits on one line when bold; 11 Dec 2026 — hover / selected
// colours come from .nav-item in globals.css, never inline.
import { useAuth } from "@/context/AuthContext";
import { badgeText } from "@/lib/api/actionItems";
import { ChevronsLeft, ChevronsRight, LogOut, Settings } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useActionItems } from "./ActionItemsContext";
import BrandMark from "./BrandMark";
import { BadgeKey, isNavActive, isSettingsActive, NAV, SETTINGS_HREF } from "./nav";

export function initials(name: string | null | undefined): string {
  const parts = (name ?? "").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return ((parts[0][0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

/** Badge counts by key, from the shared action-items fetch. */
export function useBadgeCounts(): Record<BadgeKey, number> {
  const { data } = useActionItems();
  return { actions: data?.total ?? 0, restock: data?.restock.count ?? 0 };
}

export function NavBadge({ kind, count, compact = false }: { kind: BadgeKey; count: number; compact?: boolean }) {
  const text = badgeText(count);
  if (!text) return null;
  return (
    <span className={`nav-badge nav-badge--${kind}${compact ? " nav-badge--dot" : ""}`}>
      {text}
      <span className="sr-only">{kind === "actions" ? " menunggu tindakan Anda" : " part perlu diisi"}</span>
    </span>
  );
}

interface SidebarProps {
  variant: "full" | "rail";
  // Laptop: collapse / expand (remembered). N5 open / iPad: opens the full
  // menu over the page instead.
  onToggle: () => void;
  toggleLabel: string;
}

export default function Sidebar({ variant, onToggle, toggleLabel }: SidebarProps) {
  const pathname = usePathname();
  const { user, organization, logout } = useAuth();
  const counts = useBadgeCounts();
  const rail = variant === "rail";
  const settingsActive = isSettingsActive(pathname);

  // Rail only: the item's name next to it on hover / keyboard focus.
  // 14 Dec 2026 (fix) — rendered into <body> through a portal. Drawn inside
  // the rail it never showed in Safari: the rail is a sticky, scrolling box,
  // and WebKit clips a position:fixed child of such a box. In <body> nothing
  // can clip it, in any browser.
  const [tip, setTip] = useState<{ label: string; y: number } | null>(null);
  const tipProps = (label: string) => rail ? {
    onMouseEnter: (e: React.MouseEvent<HTMLElement>) => showTip(label, e.currentTarget),
    onFocus: (e: React.FocusEvent<HTMLElement>) => showTip(label, e.currentTarget),
    onMouseLeave: () => setTip(null),
    onBlur: () => setTip(null),
  } : {};
  // A tap on a touch screen fires hover + focus; don't leave the name hanging
  // after the page has changed.
  useEffect(() => { setTip(null); }, [pathname]);
  function showTip(label: string, el: HTMLElement) {
    const r = el.getBoundingClientRect();
    setTip({ label, y: r.top + r.height / 2 });
  }

  return (
    <aside className={`sb ${rail ? "sb--rail" : "sb--full"}`} aria-label="Menu utama" onScroll={() => setTip(null)}>
      <div className="sb-head">
        {rail ? (
          <Link href="/dashboard" aria-label="Ringkasan" style={{ display: "flex" }}><BrandMark size={32} /></Link>
        ) : (
          <Image
            src="/Logo-teks-dark.png" alt="Arthasee" width={150} height={40} priority
            style={{ width: "150px", height: "auto" }}
          />
        )}
        <button type="button" className="sb-toggle" onClick={onToggle} aria-label={toggleLabel} title={toggleLabel}>
          {rail ? <ChevronsRight size={16} /> : <ChevronsLeft size={16} />}
        </button>
      </div>

      {!rail && organization?.name && (
        <div className="sb-org">
          <div className="sb-org-label">Bengkel Aktif</div>
          <div className="sb-org-name">{organization.name}</div>
        </div>
      )}

      <nav className="sb-nav">
        {NAV.map((item) => {
          const active = isNavActive(item, pathname);
          const Icon = item.icon;
          const count = item.badge ? counts[item.badge] : 0;
          return (
            <Link
              key={item.href} href={item.href}
              className="nav-item sb-item" aria-current={active ? "page" : undefined}
              aria-label={rail ? item.label : undefined}
              {...tipProps(item.label)}
            >
              <Icon size={rail ? 20 : 17} aria-hidden="true" />
              {!rail && <span className="sb-label">{item.label}</span>}
              {item.badge && <NavBadge kind={item.badge} count={count} compact={rail} />}
            </Link>
          );
        })}
      </nav>

      <div className="sb-foot">
        <Link
          href={SETTINGS_HREF} className="nav-item sb-item"
          aria-current={settingsActive ? "page" : undefined} aria-label={rail ? "Pengaturan Bengkel" : undefined}
          {...tipProps("Pengaturan Bengkel")}
        >
          <Settings size={rail ? 20 : 16} aria-hidden="true" />
          {!rail && <span className="sb-label">Pengaturan Bengkel</span>}
        </Link>

        {rail ? (
          <>
            <div className="sb-avatar" title={user?.full_name ?? ""} aria-hidden="true">{initials(user?.full_name)}</div>
            <button type="button" className="nav-item sb-item sb-logout" onClick={logout} aria-label="Keluar" {...tipProps("Keluar")}>
              <LogOut size={18} aria-hidden="true" />
            </button>
          </>
        ) : (
          <>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 2, overflowWrap: "anywhere" }}>{user?.full_name}</div>
            <div style={{ fontSize: 12, color: "var(--steel)", marginBottom: 10, overflowWrap: "anywhere" }}>{user?.email}</div>
            <button onClick={logout} className="btn-ghost" style={{ width: "100%", fontSize: 13 }}>
              <LogOut size={14} /> Keluar
            </button>
          </>
        )}
      </div>

      {rail && tip && typeof document !== "undefined" && createPortal(
        <div className="sb-tip" style={{ top: tip.y }} aria-hidden="true">{tip.label}</div>,
        document.body,
      )}
    </aside>
  );
}
