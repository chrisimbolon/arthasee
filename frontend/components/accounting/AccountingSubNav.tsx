"use client";
// =============================================================================
// === frontend/components/accounting/AccountingSubNav.tsx ===
// =============================================================================
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef } from "react";

// Task 5.2 — /journal now exists, extending the list per the comment
// this file shipped with in Task 5.1.
// 27 Aug 2026 — /operating-expenses added, Made's own confirmed real
// request: a guided alternative to the generic Manual Adjusting
// Journal for a recurring operating cost.
// 29 Aug 2026 — /assets added: real fixed asset register & automated
// depreciation, Made's own confirmed request.
// 1 Sep 2026 — /kas-harian added: Kas Harian, a plain-language daily
// cash view distinct from /journal (which stays exactly as-is,
// audit-grade, untouched) — Made's own confirmed real request.
// 4 Sep 2026 — /general-ledger added: Buku Besar, an account-centric
// view of the same real ledger /journal shows chronologically. Slotted
// right after Jurnal, matching the design review's own tab ordering.
// 9 Sep 2026 — /reconciliation added: Rekonsiliasi Bank, manual
// bank-statement matching against the real ledger (Phase 17, Task
// 17.3). Slotted right after Kas Harian — both are Cash/Bank-account
// lenses on the same underlying ledger.
// 19 Sep 2026 — /control-accounts added: Cek Akun Kontrol, compares AR /
// AP / Inventory ledger balances against their real subledgers (Phase 18,
// Task 18.2). Slotted right after Rekonsiliasi — both are "does the ledger
// agree with the outside world" checks.
const SUBNAV = [
  { href: "/dashboard/accounting/reports",  label: "Laporan" },
  { href: "/dashboard/accounting/accounts", label: "Daftar Akun" },
  { href: "/dashboard/accounting/journal",  label: "Jurnal" },
  { href: "/dashboard/accounting/general-ledger", label: "Buku Besar" },
  { href: "/dashboard/accounting/kas-harian", label: "Kas Harian" },
  { href: "/dashboard/accounting/reconciliation", label: "Rekonsiliasi" },
  { href: "/dashboard/accounting/control-accounts", label: "Cek Akun Kontrol" },
  { href: "/dashboard/accounting/operating-expenses", label: "Beban Operasional" },
  { href: "/dashboard/accounting/assets", label: "Aset Tetap" },
  // 9 Oct 2026 — /tax-remittances added: Setoran Pajak Bulanan, PPh
  // 23 self-remit + PPh Final UMKM (PP 55/2022). Slotted right after
  // Aset Tetap, matching this list's own convention of appending the
  // newest tab last.
  { href: "/dashboard/accounting/tax-remittances", label: "Pajak Bulanan" },
];

export default function AccountingSubNav() {
  const pathname = usePathname();
  // 15 Dec 2026 ("uang di HP") — ten tabs don't fit a phone (or the Oppo N5
  // open): the row scrolls sideways (.subnav-row in globals.css) and the
  // current tab is brought into view. Trailing slash tolerated, so the
  // current tab is found however the page was reached.
  const current = pathname && pathname.length > 1 && pathname.endsWith("/") ? pathname.slice(0, -1) : pathname;
  const activeRef = useRef<HTMLAnchorElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [current]);

  return (
    <div className="subnav-row" style={{ display: "flex", gap: 20, marginBottom: 24, borderBottom: "1px solid var(--line)" }}>
      {SUBNAV.map((item) => {
        const active = current === item.href;
        return (
          <Link
            key={item.href}
            ref={active ? activeRef : undefined}
            href={item.href}
            // 11 Dec 2026 — colours, hover and the selected underline come
            // from .subnav-tab in globals.css; only layout stays inline.
            className="subnav-tab"
            aria-current={active ? "page" : undefined}
            style={{ fontSize: 13.5, padding: "0 2px 10px", marginBottom: -1 }}
          >
            {item.label}
          </Link>
        );
      })}
    </div>
  );
}
