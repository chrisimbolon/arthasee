"use client";
// =============================================================================
// === frontend/components/ui/Sheet.tsx ===
// =============================================================================
// 15 Dec 2026 — the confirm sheet, shared. A bottom sheet on phones, a small
// centred dialog from 700 px up (styles: .sheet-* in globals.css). First
// built inside ActionItemsCard (14 Dec); now also used by the Work Order
// page for Selesaikan and Batalkan, so every "are you sure?" in the owner
// app behaves the same:
//   - focus moves to the sheet itself — never to the confirm button (a held
//     Enter from the button that opened it must not confirm) and not to any
//     button (iOS Safari draws a focus ring round it)
//   - Escape or a tap on the dimmed page closes it, unless `busy`
//   - Tab stays inside; the page behind doesn't scroll; focus goes back to
//     the button that opened it
import { readinessBlockFromError } from "@/lib/readiness";
import { useEffect, useId, useRef } from "react";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled])';

export default function Sheet({ title, onClose, busy = false, children }: {
  title: React.ReactNode;
  onClose: () => void;
  // While true (a request is running) the sheet cannot be dismissed.
  busy?: boolean;
  children: React.ReactNode;
}) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const busyRef = useRef(busy);
  const closeRef = useRef(onClose);
  useEffect(() => { busyRef.current = busy; }, [busy]);
  useEffect(() => { closeRef.current = onClose; }, [onClose]);

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    panelRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busyRef.current) { e.preventDefault(); closeRef.current(); return; }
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
      if (opener && document.contains(opener)) opener.focus();
    };
  }, []);

  return (
    <div className="sheet-root">
      <div className="sheet-scrim" onClick={() => { if (!busyRef.current) closeRef.current(); }} aria-hidden="true" />
      <div ref={panelRef} className="sheet-panel" role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <div className="sheet-grip" aria-hidden="true" />
        <h3 id={titleId} className="sheet-title">{title}</h3>
        {children}
      </div>
    </div>
  );
}

/** The error block used inside a sheet: a headline and the server's reasons. */
export function SheetError({ error }: { error: SheetErrorValue | null }) {
  if (!error) return null;
  return (
    <div className="sheet-error" role="alert">
      <strong>{error.headline}</strong>
      {error.lines.map((l, i) => <div key={i}>{l}</div>)}
    </div>
  );
}

export type SheetErrorValue = { headline: string; lines: string[] };

/**
 * A failed request, as the sheet shows it: the readiness gate's own reasons
 * when it was the gate (409 with blocks), else the server's message.
 */
export function sheetErrorFrom(err: unknown, headline: string): SheetErrorValue {
  const gate = readinessBlockFromError(err, headline);
  if (gate) return { headline: gate.headline, lines: gate.blocks.map((b) => b.message) };
  const apiMessage = (err as { response?: { data?: { message?: string } } } | null)?.response?.data?.message;
  return { headline, lines: [apiMessage || "Coba lagi sebentar, atau buka halaman detailnya."] };
}
