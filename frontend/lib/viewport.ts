// =============================================================================
// === frontend/lib/viewport.ts ===
// =============================================================================
// 14 Dec 2026 — Arthasee on phones ("Arthasee di HP", agreed with Pak Made).
//
// One rule for every device: the WIDTH of the window decides the layout, never
// the phone brand or model.
//
//   wide    ≥ 1200 px  laptop / desktop — full sidebar, can be collapsed
//   medium  700–1199   Oppo Find N5 open (~840), iPad, small laptop — icon rail
//   narrow  < 700      every phone, N5 closed, iPhone 8 Plus (414) — top bar +
//                      bottom bar, the rest of the menu in a drawer
//
// The same two numbers are used by the @media rules in globals.css (search
// "Arthasee di HP"). Change them together.
//
// When the N5 is folded or unfolded the window width changes and matchMedia
// fires, so the layout switches on the spot — no reload.
import { useSyncExternalStore } from "react";

export const BREAKPOINT_MEDIUM = 700;
export const BREAKPOINT_WIDE = 1200;

export type ViewportMode = "wide" | "medium" | "narrow";

// .98 so a fractional width (zoomed browsers report e.g. 699.5) still lands in
// exactly one band — the same queries are written in globals.css.
const NARROW_QUERY = `(max-width: ${BREAKPOINT_MEDIUM - 0.02}px)`;
const WIDE_QUERY = `(min-width: ${BREAKPOINT_WIDE}px)`;

function read(): ViewportMode {
  if (window.matchMedia(NARROW_QUERY).matches) return "narrow";
  if (window.matchMedia(WIDE_QUERY).matches) return "wide";
  return "medium";
}

function subscribe(onChange: () => void): () => void {
  const lists = [window.matchMedia(NARROW_QUERY), window.matchMedia(WIDE_QUERY)];
  // Safari 13 and older only know addListener; iOS 16 (Chris's iPhone 8 Plus,
  // the oldest we support) has addEventListener, but this costs nothing.
  lists.forEach((l) => (l.addEventListener ? l.addEventListener("change", onChange) : l.addListener(onChange)));
  return () => lists.forEach((l) => (l.removeEventListener ? l.removeEventListener("change", onChange) : l.removeListener(onChange)));
}

/** The current layout band; re-renders when the window crosses a breakpoint. */
export function useViewportMode(): ViewportMode {
  // Server snapshot: "wide" — the static export prerenders the dashboard as a
  // loading spinner (auth is client-side), so the shell itself is only ever
  // rendered in the browser with the real value.
  return useSyncExternalStore(subscribe, read, () => "wide");
}
