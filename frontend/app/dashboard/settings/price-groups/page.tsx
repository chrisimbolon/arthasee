"use client";
// =============================================================================
// === frontend/app/dashboard/settings/price-groups/page.tsx ===
// =============================================================================
// 27 Dec 2026 — Pengaturan -> Golongan Harga (Pak Made: Polisi, Perusahaan,
// Reguler, Teman). Each shop names its own groups, so a new shop starts with
// none and can fill in Pak Made's three as an example. The whole page is saved
// at once. Owner-only to save (403 otherwise), same as the other tabs.
import {
  PriceGroup, PriceGroupInput, priceGroupsApi, PriceGroupSettings, REGULAR_NAME,
} from "@/lib/api/priceGroups";
import type { CustomerType } from "@/lib/api/service";
import SettingsSubNav from "@/components/settings/SettingsSubNav";
import { AlertTriangle, Check, Loader2, Plus, Save } from "lucide-react";
import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";

const EXAMPLE_PRICE = 175000;
const PERCENT_MIN = -90;
const PERCENT_MAX = 100;

interface Row {
  key:           string;
  id?:           string;
  name:          string;
  customer_type: CustomerType;
  percent:       string;   // as typed: "-10"
  is_active:     boolean;
  customers:     number;
  in_use:        boolean;
}

function rowFrom(g: PriceGroup): Row {
  return {
    key: g.id, id: g.id, name: g.name, customer_type: g.customer_type, percent: String(g.labor_percent),
    is_active: g.is_active, customers: g.customer_count, in_use: g.in_use,
  };
}

function newRow(name = "", customer_type: CustomerType = "INDIVIDUAL"): Row {
  return { key: crypto.randomUUID(), name, customer_type, percent: "0", is_active: true, customers: 0, in_use: false };
}

function percentOf(row: Row): number | null {
  if (!/^-?\d{1,3}$/.test(row.percent.trim())) return null;
  const n = Number(row.percent);
  return n >= PERCENT_MIN && n <= PERCENT_MAX ? n : null;
}

// Same rounding as pricing.labor_price(): to the nearest Rp 1.000.
function example(percent: number): string {
  const price = percent === 0 ? EXAMPLE_PRICE : Math.round((EXAMPLE_PRICE * (100 + percent)) / 100 / 1000) * 1000;
  return price.toLocaleString("id-ID");
}

function problemOf(rows: Row[]): string | null {
  const seen = new Set<string>();
  for (const r of rows) {
    const name = r.name.trim().replace(/\s+/g, " ").toLowerCase();
    if (!name) return "Isi nama setiap golongan.";
    if (name === REGULAR_NAME.toLowerCase()) return "Reguler sudah ada sebagai harga dasar — pakai nama lain.";
    if (seen.has(name)) return `Nama "${r.name.trim()}" dipakai dua kali.`;
    if (percentOf(r) === null) return `Persen jasa ${r.name.trim()} harus angka bulat antara ${PERCENT_MIN} dan ${PERCENT_MAX}.`;
    seen.add(name);
  }
  return null;
}

export default function PriceGroupSettingsPage() {
  const [settings, setSettings] = useState<PriceGroupSettings | null>(null);
  const [failed, setFailed] = useState(false);
  const [rows, setRows] = useState<Row[]>([]);
  const [show, setShow] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const take = (s: PriceGroupSettings) => {
    setSettings(s); setRows(s.groups.map(rowFrom)); setShow(s.show_on_estimate);
  };
  useEffect(() => { priceGroupsApi.get().then(take).catch(() => setFailed(true)); }, []);

  const canEdit = settings?.can_edit ?? false;
  const locked = !canEdit || saving;
  const change = (key: string, patch: Partial<Row>) => {
    setSaved(false);
    setRows((prev) => prev.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  };
  const add = (...more: Row[]) => { setSaved(false); setRows((prev) => [...prev, ...more]); };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    const problem = problemOf(rows);
    if (problem) { setError(problem); return; }
    setSaving(true); setError(null); setSaved(false);
    try {
      const groups: PriceGroupInput[] = rows.map((r) => ({
        id: r.id, name: r.name.trim(), customer_type: r.customer_type,
        labor_percent: percentOf(r) ?? 0, is_active: r.is_active,
      }));
      take(await priceGroupsApi.save({ show_on_estimate: show, groups }));
      setSaved(true);
    } catch (err) {
      const data = (err as { response?: { data?: { message?: string } } })?.response?.data;
      setError(data?.message || "Gagal menyimpan golongan harga.");
    } finally {
      setSaving(false);
    }
  };

  if (failed) {
    return <div style={{ color: "var(--danger)" }}>Golongan harga gagal dimuat — muat ulang halaman.</div>;
  }
  if (!settings) {
    return <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>;
  }

  return (
    <div style={{ maxWidth: 960 }}>
      <SettingsSubNav />
      <h1 className="display" style={{ fontSize: 26, marginBottom: 4, textTransform: "none" }}>Golongan Harga</h1>
      <p style={{ color: "var(--steel)", fontSize: 14, marginBottom: 24, maxWidth: 700, lineHeight: 1.55 }}>
        Dipilih sekali di data <Link href="/dashboard/customers" style={{ color: "var(--rust)" }}>pelanggan</Link>, lalu
        estimasi memakai harganya. Harga part dan oli diisi per barang di formulir part
        (<Link href="/dashboard/inventory" style={{ color: "var(--rust)" }}>Spare Parts &amp; Jasa</Link>); yang kosong
        ikut Reguler. Harga jasa memakai persen di bawah, dibulatkan ke Rp 1.000 terdekat.
      </p>

      {!canEdit && (
        <div style={{ background: "var(--paper-3)", color: "var(--steel)", padding: "10px 14px", borderRadius: 6, fontSize: 13, marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
          <AlertTriangle size={15} /> Hanya pemilik bengkel yang bisa mengubah pengaturan ini.
        </div>
      )}
      {error && (
        <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "10px 14px", borderRadius: 5, fontSize: 13, marginBottom: 16 }}>
          {error}
        </div>
      )}

      <form onSubmit={handleSave} className="card" style={{ padding: 0 }}>
        {/* relative: keeps the table's sr-only header inside this scroll box. */}
        <div style={{ overflowX: "auto", position: "relative" }}>
          <table className="data-table" style={{ minWidth: 780 }}>
            <thead>
              <tr>
                <th scope="col" style={{ width: "23%" }}>Golongan</th>
                <th scope="col" style={{ width: "23%" }}>Jenis pelanggan</th>
                <th scope="col" style={{ width: "27%" }}>Harga jasa</th>
                <th scope="col" style={{ width: "12%", textAlign: "right" }}>Pelanggan</th>
                <th scope="col" style={{ width: "15%" }}><span className="sr-only">Tindakan</span></th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <span style={{ background: "var(--paper-2)", borderRadius: 99, padding: "3px 10px", fontSize: 12.5, fontWeight: 600 }}>{REGULAR_NAME}</span>
                </td>
                <td style={{ fontSize: 13.5, color: "var(--steel)" }}>Semua</td>
                <td style={{ fontSize: 13.5, color: "var(--steel)" }}>Harga Daftar Jasa</td>
                <td style={{ fontSize: 13, color: "var(--steel)", textAlign: "right" }}>lainnya</td>
                <td style={{ fontSize: 13, color: "var(--steel)", textAlign: "right" }}>Harga dasar</td>
              </tr>
              {rows.map((r) => {
                const percent = percentOf(r);
                const label = r.name.trim() || "golongan baru";
                return (
                  <tr key={r.key} style={{ opacity: r.is_active ? 1 : 0.6 }}>
                    <td>
                      <input className="input" style={{ fontWeight: 600 }} maxLength={40} placeholder="Nama golongan" disabled={locked}
                        aria-label="Nama golongan" value={r.name} onChange={(e) => change(r.key, { name: e.target.value })} />
                    </td>
                    <td>
                      <select className="input" aria-label={`Jenis pelanggan ${label}`} value={r.customer_type}
                        disabled={locked || r.customers > 0}
                        title={r.customers > 0 ? "Masih dipakai pelanggan — jenisnya tidak bisa diubah" : undefined}
                        onChange={(e) => change(r.key, { customer_type: e.target.value as CustomerType })}>
                        <option value="INDIVIDUAL">Perorangan</option>
                        <option value="INSTITUTIONAL">Institusi/Tender</option>
                      </select>
                    </td>
                    <td>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        {/* type="text": a phone's number keypad has no minus sign. */}
                        <input className="input mono" style={{ width: 72, textAlign: "right", borderColor: percent === null ? "var(--danger)" : undefined }}
                          aria-label={`Penyesuaian harga jasa ${label}, dalam persen`} aria-invalid={percent === null || undefined}
                          value={r.percent} disabled={locked}
                          onChange={(e) => change(r.key, { percent: e.target.value.replace(/[^\d-]/g, "").slice(0, 4) })} />
                        <span>%</span>
                        {percent !== null && (
                          <span style={{ fontSize: 12, lineHeight: 1.4, color: "var(--steel)" }}>
                            {EXAMPLE_PRICE.toLocaleString("id-ID")} jadi<br />
                            <strong className="mono" style={{ color: "var(--ink)" }}>{example(percent)}</strong>
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="mono" style={{ textAlign: "right" }}>{r.customers}</td>
                    <td style={{ textAlign: "right" }}>
                      {canEdit && (r.in_use ? (
                        <button type="button" className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px" }} disabled={saving}
                          aria-label={`${r.is_active ? "Nonaktifkan" : "Aktifkan"} ${label}`}
                          onClick={() => change(r.key, { is_active: !r.is_active })}>
                          {r.is_active ? "Nonaktifkan" : "Aktifkan"}
                        </button>
                      ) : (
                        <button type="button" className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 10px" }} disabled={saving}
                          aria-label={`Hapus ${label}`}
                          onClick={() => { setSaved(false); setRows((prev) => prev.filter((x) => x.key !== r.key)); }}>
                          Hapus
                        </button>
                      ))}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {canEdit && (
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", padding: "12px 16px", borderBottom: "1px solid var(--line)" }}>
            <button type="button" className="btn-ghost" style={{ fontSize: 13 }} disabled={saving} onClick={() => add(newRow())}>
              <Plus size={14} /> Tambah golongan
            </button>
            {rows.length === 0 && (
              <button type="button" className="btn-ghost" style={{ fontSize: 13 }} disabled={saving}
                onClick={() => add(newRow("Teman"), newRow("Polisi", "INSTITUTIONAL"), newRow("Perusahaan", "INSTITUTIONAL"))}>
                Isi contoh: Teman, Polisi, Perusahaan
              </button>
            )}
          </div>
        )}

        <label style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 20, padding: "14px 16px", borderBottom: "1px solid var(--line)", cursor: locked ? "default" : "pointer" }}>
          <span>
            <span style={{ display: "block", fontSize: 14, fontWeight: 700 }}>Tampilkan golongan di estimasi</span>
            <span style={{ display: "block", fontSize: 12.5, color: "var(--steel)", marginTop: 3 }}>
              Kalau dimatikan, nama golongan tidak muncul di halaman estimasi. Harganya tetap terisi otomatis.
            </span>
          </span>
          <span style={{ display: "inline-flex", alignItems: "center", gap: 10, flexShrink: 0, fontSize: 13.5, fontWeight: 700 }}>
            <span aria-hidden="true">{show ? "ON" : "OFF"}</span>
            <span className="switch">
              <input type="checkbox" role="switch" checked={show} disabled={locked}
                onChange={(e) => { setSaved(false); setShow(e.target.checked); }} />
              <span aria-hidden="true" />
            </span>
          </span>
        </label>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, flexWrap: "wrap", padding: "14px 16px" }}>
          <p style={{ fontSize: 12.5, color: "var(--steel)", maxWidth: 600, lineHeight: 1.5 }}>
            Golongan yang sudah dipakai tidak bisa dihapus, hanya dinonaktifkan: pelanggannya memakai harga Reguler
            sampai diaktifkan lagi. Estimasi dan invoice lama tidak berubah. Nama golongan tidak tercetak untuk pelanggan.
          </p>
          <button className="btn-rust" type="submit" disabled={locked}>
            {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : saved ? <Check size={15} /> : <Save size={15} />}
            {saved ? "Tersimpan" : "Simpan"}
          </button>
        </div>
      </form>
    </div>
  );
}
