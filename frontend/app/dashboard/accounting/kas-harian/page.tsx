"use client";
// =============================================================================
// === frontend/app/dashboard/accounting/kas-harian/page.tsx ===
// =============================================================================
// 1 Sep 2026 — Kas Harian. Made's own confirmed real request: a
// plain-language daily cash view, distinct from /journal (which
// stays exactly as-is, audit-grade, untouched). Built from Made and
// Chris's own approved mockup. Reuses the already-posted ledger via
// accountingApi.dailyCashActivity() — no second cash ledger table.
//
// "Kasir Balanced" is cosmetic/status-only for v1, per Chris's own
// confirmed scope call — no real till-closing/cash-drawer count
// feature exists yet, so this never claims to reconcile against a
// physical count, only against what's already posted.
//
// 2 Sep 2026 — detail panel now shows BOTH posting_date (the real
// transaction/business date — the same field this whole page's
// date picker filters on) and created_at (when the DB row was
// actually inserted), clearly labeled as two separate things. Real
// UX bug found live: the panel used to show only created_at under
// the bare label "Waktu," which reads as "the date this belongs
// to" but isn't — for backdated or test data the two genuinely
// diverge, and a single ambiguous label made that look like a
// filtering bug when it wasn't one. daily_cash_activity() already
// returns posting_date on every row; this was a display gap, not a
// backend gap.
//
// 15 Dec 2026 ("uang di HP", Phase 4) — on phones (< 700 px):
//   - ‹ › steps a day back / forward next to the date, "Hari ini" jumps back
//   - Arus Kas Bersih first and large, Masuk / Keluar side by side under it
//   - the filter tabs scroll sideways instead of stacking
//   - one list; tapping a row opens its detail in a sheet (the side panel
//     is a laptop thing)
//   - "Catat Pembayaran" button — straight to the unpaid invoices
// Laptops look exactly as before, plus the ‹ › day buttons.
import AccountingSubNav from "@/components/accounting/AccountingSubNav";
import Sheet from "@/components/ui/Sheet";
import { useViewportMode } from "@/lib/viewport";
import {
  accountingApi, DailyCashActivityDirection, DailyCashActivityResponse,
  DailyCashActivityRow,
} from "@/lib/api/accounting";
import {
  ArrowDownCircle, ArrowLeftRight, ArrowUpCircle, ChevronLeft, ChevronRight, Loader2, Plus, Search,
} from "lucide-react";
import Link from "next/link";
import { ChangeEvent, useEffect, useMemo, useState } from "react";

function toNumber(value: string | number): number {
  return typeof value === "string" ? parseFloat(value) : value;
}

function formatRupiah(value: string | number): string {
  return new Intl.NumberFormat("id-ID", {
    style: "currency", currency: "IDR", maximumFractionDigits: 0,
  }).format(toNumber(value));
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
}

// A calendar day moved by `days`, on the phone's own calendar (never via
// UTC: at 06.00 WIB the UTC date is still yesterday).
function shiftISO(iso: string, days: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const date = new Date(y, m - 1, d + days);
  const yy = date.getFullYear();
  const mm = String(date.getMonth() + 1).padStart(2, "0");
  const dd = String(date.getDate()).padStart(2, "0");
  return `${yy}-${mm}-${dd}`;
}

function dayLabel(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("id-ID", { weekday: "long", day: "numeric", month: "long" });
}

function todayISO(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

type TabFilter = "ALL" | DailyCashActivityDirection;

const TABS: { id: TabFilter; label: (data: DailyCashActivityResponse | null) => string }[] = [
  { id: "ALL",      label: (d) => `Semua Aktivitas (${d ? d.activities.length : 0})` },
  { id: "in",       label: (d) => `Uang Masuk (${d ? d.in_count : 0})` },
  { id: "out",      label: (d) => `Uang Keluar (${d ? d.out_count : 0})` },
  { id: "mutation", label: (d) => `Mutasi Internal (${d ? d.mutation_count : 0})` },
];

function DirectionIcon({ direction }: { direction: DailyCashActivityDirection }) {
  if (direction === "in")  return <ArrowUpCircle size={16} style={{ color: "var(--workshop)" }} />;
  if (direction === "out") return <ArrowDownCircle size={16} style={{ color: "var(--danger)" }} />;
  return <ArrowLeftRight size={16} style={{ color: "var(--steel)" }} />;
}

function activityTitle(row: DailyCashActivityRow): string {
  if (row.direction === "mutation") {
    return `${row.from_account_name} → ${row.to_account_name}`;
  }
  return row.memo || row.category;
}

function ActivityDetail({ selected }: { selected: DailyCashActivityRow }) {
  return (
    <>
      <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>Status &amp; Waktu</div>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13, marginBottom: 4 }}>
        <span style={{ color: "var(--steel)" }}>No. Entri</span>
        <span className="mono">{selected.entry_number}</span>
      </div>
      {/* 2 Sep 2026 — real UX fix: this used to show only
          created_at (when the DB row was actually
          inserted) under the bare label "Waktu," easily
          mistaken for the transaction date the entry is
          actually filed under (posting_date — the real
          field this whole page filters by). For backdated
          or test data the two can genuinely differ.
          Showing both, clearly labeled, matches what's
          already returned by daily_cash_activity() and
          removes the ambiguity rather than picking one
          and hiding the other. */}
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13, marginBottom: 4 }}>
        <span style={{ color: "var(--steel)" }}>Tanggal Transaksi</span>
        <span>{new Date(selected.posting_date).toLocaleDateString("id-ID")}</span>
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 12, marginBottom: 14, color: "var(--steel)" }}>
        <span>Dicatat pada</span>
        <span>{new Date(selected.created_at).toLocaleString("id-ID")}</span>
      </div>

      <div style={{ fontSize: 11, color: "var(--steel)", textTransform: "uppercase", marginBottom: 6 }}>
        {selected.direction === "mutation" ? "Rincian Mutasi" : "Rincian Akun"}
      </div>
      {selected.direction === "mutation" ? (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13, marginBottom: 4 }}>
            <span style={{ color: "var(--steel)" }}>Dari</span>
            <span className="mono" style={{ textAlign: "right" }}>{selected.from_account_code} — {selected.from_account_name}</span>
          </div>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13, marginBottom: 14 }}>
            <span style={{ color: "var(--steel)" }}>Ke</span>
            <span className="mono" style={{ textAlign: "right" }}>{selected.to_account_code} — {selected.to_account_name}</span>
          </div>
        </>
      ) : (
        <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: 13, marginBottom: 14 }}>
          <span style={{ color: "var(--steel)" }}>Akun</span>
          <span className="mono" style={{ textAlign: "right" }}>{selected.account_code} — {selected.account_name}</span>
        </div>
      )}

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", paddingTop: 14, borderTop: "1px solid var(--line)" }}>
        <span style={{ fontSize: 14, fontWeight: 700 }}>Jumlah</span>
        <span className="mono" style={{ fontSize: 18, fontWeight: 700 }}>{formatRupiah(selected.amount)}</span>
      </div>

      <Link
        href="/dashboard/accounting/journal"
        style={{ display: "inline-block", fontSize: 12, color: "var(--rust)", marginTop: 16 }}
      >
        Lihat entri lengkap di Jurnal →
      </Link>
    </>
  );
}

export default function KasHarianPage() {
  const narrow = useViewportMode() === "narrow";
  // Phones: the tapped row's detail, in a sheet.
  const [sheetRow, setSheetRow] = useState<DailyCashActivityRow | null>(null);
  const [date, setDate] = useState(todayISO());
  const [data, setData] = useState<DailyCashActivityResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<TabFilter>("ALL");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    // 15 Dec 2026 — with ‹ › a few quick taps fire several requests; only
    // the answer for the day now on screen may fill the page.
    let current = true;
    setLoading(true);
    setSheetRow(null);
    accountingApi.dailyCashActivity(date).then((d) => {
      if (!current) return;
      setData(d);
      setSelectedId(d && d.activities.length > 0 ? d.activities[0].journal_entry_id : null);
      setLoading(false);
    });
    return () => { current = false; };
  }, [date]);

  const filtered = useMemo(() => {
    if (!data) return [];
    let rows = data.activities;
    if (tab !== "ALL") rows = rows.filter((r) => r.direction === tab);
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      rows = rows.filter((r) =>
        activityTitle(r).toLowerCase().includes(q) ||
        r.category.toLowerCase().includes(q) ||
        r.entry_number.toLowerCase().includes(q)
      );
    }
    return rows;
  }, [data, tab, search]);

  const selected = filtered.find((r) => r.journal_entry_id === selectedId) ?? filtered[0] ?? null;

  const netCash = data ? toNumber(data.net_cash) : 0;

  return (
    <div>
      <h1 className="display kh-title" style={{ fontSize: 34 }}>Kas Harian</h1>
      <div style={{ color: "var(--steel)", fontSize: 14, marginTop: 4, marginBottom: 20 }}>
        Pantau seluruh pergerakan uang masuk dan keluar secara real-time tanpa pusing jurnal umum.
      </div>

      <AccountingSubNav />

      <div className="kh-bar">
        <div className="kh-date">
          <div className="label">Tanggal</div>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <button type="button" className="btn-ghost kh-step" onClick={() => setDate((d) => shiftISO(d, -1))} aria-label="Hari sebelumnya">
              <ChevronLeft size={18} aria-hidden="true" />
            </button>
            <input
              type="date" className="input" value={date} max={todayISO()} aria-label="Tanggal"
              onChange={(e: ChangeEvent<HTMLInputElement>) => { if (e.target.value) setDate(e.target.value); }}
            />
            <button
              type="button" className="btn-ghost kh-step" onClick={() => setDate((d) => shiftISO(d, 1))}
              disabled={date >= todayISO()} aria-label="Hari berikutnya"
            >
              <ChevronRight size={18} aria-hidden="true" />
            </button>
          </div>
          <div className="kh-day">
            {dayLabel(date)}
            {date !== todayISO() && (
              <button type="button" className="kh-today" onClick={() => setDate(todayISO())}>Hari ini</button>
            )}
          </div>
        </div>
        <Link href="/dashboard/invoices?status=belum-lunas&untuk=bayar" className="btn-rust kh-pay">
          <Plus size={16} aria-hidden="true" /> Catat Pembayaran
        </Link>
        <div className="kh-search" style={{ position: "relative", minWidth: 240 }}>
          <div className="label">&nbsp;</div>
          <Search size={14} style={{ position: "absolute", left: 10, top: 12, color: "var(--steel)" }} />
          <input
            type="text" className="input" placeholder="Cari deskripsi, kategori, no. entri..."
            style={{ paddingLeft: 30, width: "100%" }}
            value={search}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setSearch(e.target.value)}
          />
        </div>
      </div>

      {loading ? (
        <div className="card" style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: 60, color: "var(--steel)" }}>
          <Loader2 size={20} style={{ animation: "spin 1s linear infinite" }} />
        </div>
      ) : !data ? (
        <div className="card" style={{ textAlign: "center", color: "var(--steel-lt)", padding: 40 }}>
          Tidak bisa memuat data kas harian.
        </div>
      ) : (
        <>
          <div className="kh-sum">
            <div className="card">
              <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--steel)", textTransform: "uppercase", marginBottom: 8 }}>
                Total Uang Masuk
              </div>
              <div className="mono" style={{ fontSize: 26, fontWeight: 600, color: "var(--workshop)" }}>
                {formatRupiah(data.total_in)}
              </div>
              <div style={{ fontSize: 11.5, color: "var(--steel)", marginTop: 6 }}>{data.in_count} transaksi</div>
            </div>
            <div className="card">
              <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--steel)", textTransform: "uppercase", marginBottom: 8 }}>
                Total Uang Keluar
              </div>
              <div className="mono" style={{ fontSize: 26, fontWeight: 600, color: "var(--danger)" }}>
                {formatRupiah(data.total_out)}
              </div>
              <div style={{ fontSize: 11.5, color: "var(--steel)", marginTop: 6 }}>{data.out_count} transaksi pengeluaran</div>
            </div>
            <div className="card kh-net">
              <div style={{ fontSize: 12.5, fontWeight: 600, color: "var(--steel)", textTransform: "uppercase", marginBottom: 8 }}>
                Arus Kas Bersih (Net Cash)
              </div>
              <div className="mono" style={{ fontSize: 26, fontWeight: 600, color: netCash >= 0 ? "var(--ink)" : "var(--danger)" }}>
                {netCash >= 0 ? "+" : ""}{formatRupiah(data.net_cash)}
              </div>
              <div style={{ fontSize: 11.5, color: netCash >= 0 ? "var(--workshop)" : "var(--danger)", marginTop: 6, display: "flex", alignItems: "center", gap: 5 }}>
                <span style={{ width: 7, height: 7, borderRadius: "50%", background: netCash >= 0 ? "var(--workshop)" : "var(--danger)", display: "inline-block" }} />
                {netCash >= 0 ? "Positif" : "Negatif"} — sesuai postingan sistem
              </div>
            </div>
          </div>

          <div className="kh-tabs">
            {TABS.map((t) => (
              <button
                key={t.id} type="button" aria-pressed={tab === t.id}
                onClick={() => setTab(t.id)}
                className={tab === t.id ? "btn-rust" : "btn-ghost"}
                style={{ whiteSpace: "nowrap" }}
              >
                {t.label(data)}
              </button>
            ))}
          </div>

          <div className="kh-split">
            <div className="card" style={{ padding: 0, overflow: "hidden" }}>
              {filtered.length === 0 ? (
                <div style={{ textAlign: "center", color: "var(--steel-lt)", fontSize: 13, padding: 32 }}>
                  Tidak ada aktivitas untuk filter ini.
                </div>
              ) : (
                <div>
                  {filtered.map((row) => {
                    const isSelected = selected?.journal_entry_id === row.journal_entry_id;
                    const sign = row.direction === "in" ? "+" : row.direction === "out" ? "-" : "";
                    const amountColor = row.direction === "in" ? "var(--workshop)" : row.direction === "out" ? "var(--danger)" : "var(--steel)";
                    return (
                      <div
                        key={row.journal_entry_id}
                        role="button" tabIndex={0}
                        onClick={() => { setSelectedId(row.journal_entry_id); if (narrow) setSheetRow(row); }}
                        onKeyDown={(e: React.KeyboardEvent<HTMLDivElement>) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelectedId(row.journal_entry_id); if (narrow) setSheetRow(row); } }}
                        className="kh-row"
                        style={{
                          display: "flex", alignItems: "center", gap: 12, padding: "14px 16px",
                          borderBottom: "1px solid var(--line)", cursor: "pointer",
                          background: isSelected && !narrow ? "var(--paper-3)" : "transparent",
                        }}
                      >
                        <DirectionIcon direction={row.direction} />
                        <div style={{ width: 46, fontSize: 12, color: "var(--steel)", flexShrink: 0 }}>
                          {formatTime(row.created_at)}
                        </div>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div style={{ fontSize: 13.5, fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                            {activityTitle(row)}
                          </div>
                          <div style={{ fontSize: 11.5, color: "var(--steel)", marginTop: 2 }}>{row.category}</div>
                        </div>
                        <div className="mono" style={{ fontSize: 13.5, fontWeight: 600, color: amountColor, flexShrink: 0 }}>
                          {sign}{formatRupiah(row.amount)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="card kh-detail">
              <div className="label" style={{ marginBottom: 12 }}>Detail Transaksi</div>
              {selected === null ? (
                <div style={{ fontSize: 13, color: "var(--steel-lt)" }}>Pilih transaksi untuk melihat detail.</div>
              ) : (
                <>
                  <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>{activityTitle(selected)}</div>
                  <ActivityDetail selected={selected} />
                </>
              )}
            </div>
          </div>
        </>
      )}

      {narrow && sheetRow && (
        <Sheet title={activityTitle(sheetRow)} onClose={() => setSheetRow(null)}>
          <ActivityDetail selected={sheetRow} />
          <button type="button" className="sheet-cancel" onClick={() => setSheetRow(null)}>Tutup</button>
        </Sheet>
      )}
    </div>
  );
}
