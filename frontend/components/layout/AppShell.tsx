"use client";
// =============================================================================
// === frontend/components/layout/AppShell.tsx ===
// =============================================================================
// 14 Dec 2026 — "Arthasee di HP" (agreed with Pak Made): the frame around every
// owner page, for every screen.
//
//   wide   ≥ 1200 px  full sidebar; « collapses it to the icon rail and the
//                     choice is remembered on this device
//   medium 700–1199   icon rail; » opens the full menu over the page
//                     (Oppo Find N5 open, iPad, small laptop)
//   narrow < 700      top bar + bottom bar (Ringkasan · Work Order · Kas ·
//                     Lainnya); Lainnya opens the full menu
//                     (every phone, N5 closed, iPhone 8 Plus)
//
// Folding or unfolding the N5 crosses a breakpoint and the frame switches on
// the spot (lib/viewport.ts). Page content reflows with the @media rules in
// globals.css.
import { useViewportMode } from "@/lib/viewport";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { ActionItemsProvider } from "./ActionItemsContext";
import MobileBottomBar from "./MobileBottomBar";
import MobileTopBar from "./MobileTopBar";
import NavDrawer from "./NavDrawer";
import NewVersionBar from "./NewVersionBar";
import Sidebar from "./Sidebar";

// Per device, per browser — a convenience, never required. Wrapped in
// try/catch: private mode and locked-down browsers can throw on access.
const COLLAPSED_KEY = "arthasee.sidebar.collapsed";

function readCollapsed(): boolean {
  try { return window.localStorage.getItem(COLLAPSED_KEY) === "1"; } catch { return false; }
}

function writeCollapsed(value: boolean) {
  try { window.localStorage.setItem(COLLAPSED_KEY, value ? "1" : "0"); } catch { /* not remembered, still works */ }
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const mode = useViewportMode();
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => { setCollapsed(readCollapsed()); }, []);

  // A new page, or a window wide enough for the real sidebar, closes the menu.
  useEffect(() => { setDrawerOpen(false); }, [pathname]);
  useEffect(() => { if (mode === "wide") setDrawerOpen(false); }, [mode]);

  const openDrawer = useCallback(() => setDrawerOpen(true), []);
  const closeDrawer = useCallback(() => setDrawerOpen(false), []);

  const toggleCollapsed = useCallback(() => {
    setCollapsed((c) => { writeCollapsed(!c); return !c; });
  }, []);

  const railVariant = mode === "medium" || (mode === "wide" && collapsed);
  const toggleLabel = mode === "medium" ? "Buka menu lengkap" : collapsed ? "Lebarkan menu" : "Ciutkan menu";

  return (
    <ActionItemsProvider>
      {/* shell--rail: the sidebar is the 72 px icon rail, so the page gets the
          room back — no 1100 px cap on the content (wide tables fit). */}
      <div className={`shell shell--${mode}${railVariant ? " shell--rail" : ""}`}>
        {mode !== "narrow" && (
          <Sidebar
            variant={railVariant ? "rail" : "full"}
            onToggle={mode === "medium" ? openDrawer : toggleCollapsed}
            toggleLabel={toggleLabel}
          />
        )}
        <div className="shell-body">
          {mode === "narrow" && <MobileTopBar onOpenMenu={openDrawer} menuOpen={drawerOpen} />}
          <main className="shell-main" id="konten">
            <div className="shell-content">{children}</div>
          </main>
        </div>
        {mode === "narrow" && <MobileBottomBar onOpenMenu={openDrawer} menuOpen={drawerOpen} />}
        <NavDrawer open={drawerOpen && mode !== "wide"} onClose={closeDrawer} />
        <NewVersionBar />
      </div>
    </ActionItemsProvider>
  );
}
