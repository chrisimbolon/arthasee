"use client";
// =============================================================================
// === frontend/components/layout/ActionItemsContext.tsx ===
// =============================================================================
// 14 Dec 2026 — one fetch of GET /api/dashboard/action-items/ for the whole
// dashboard: the sidebar / bottom-bar badges and the "Perlu tindakan Anda"
// card on Ringkasan read the same numbers, so they can never disagree.
//
// Kept fresh without polling: refetched when the page changes and when the
// tab or app comes back to the front (Made switching back from WhatsApp),
// at most once every FRESH_MS unless forced. After Made approves or closes
// something from the card, the card calls refresh(true).
//
// A failed request keeps the last good numbers (or none) — badges are a hint,
// they must never block a page.
import { ActionItems, actionItemsApi } from "@/lib/api/actionItems";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

const FRESH_MS = 20_000;

interface ActionItemsValue {
  data: ActionItems | null;
  // true until the first answer (or failure) — lets the card avoid a flash.
  loading: boolean;
  refresh: (force?: boolean) => Promise<void>;
}

const ActionItemsCtx = createContext<ActionItemsValue>({
  data: null,
  loading: false,
  refresh: async () => {},
});

export function ActionItemsProvider({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [data, setData] = useState<ActionItems | null>(null);
  const [loading, setLoading] = useState(true);
  const lastFetch = useRef(0);
  const inFlight = useRef<Promise<void> | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  // Return type spelled out: refresh calls itself (forced retry below), so
  // TypeScript cannot infer it.
  const refresh = useCallback(async (force = false): Promise<void> => {
    // A forced refresh (right after an approve/close) must not reuse an answer
    // that left the server before the change — wait, then ask again.
    if (inFlight.current) return force ? inFlight.current.then(() => refresh(true)) : inFlight.current;
    if (!force && Date.now() - lastFetch.current < FRESH_MS) return;
    lastFetch.current = Date.now();
    const p = actionItemsApi.get()
      .then((d) => { if (mounted.current) setData(d); })
      .catch(() => { /* keep the last good numbers */ })
      .finally(() => {
        inFlight.current = null;
        if (mounted.current) setLoading(false);
      });
    inFlight.current = p;
    return p;
  }, []);

  // First load, then on every page change (throttled).
  useEffect(() => { void refresh(); }, [pathname, refresh]);

  useEffect(() => {
    const onVisible = () => { if (document.visibilityState === "visible") void refresh(); };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [refresh]);

  const value = useMemo(() => ({ data, loading, refresh }), [data, loading, refresh]);
  return <ActionItemsCtx.Provider value={value}>{children}</ActionItemsCtx.Provider>;
}

export function useActionItems(): ActionItemsValue {
  return useContext(ActionItemsCtx);
}
