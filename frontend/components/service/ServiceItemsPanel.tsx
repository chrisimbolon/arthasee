"use client";
// =============================================================================
// === frontend/components/service/ServiceItemsPanel.tsx ===
// =============================================================================
// 11 Dec 2026 — the "Jasa" tab of Spare Parts & Jasa (/dashboard/inventory).
//
// Why it moved: Made looked for jasa on the Spare Parts page — to him both are
// what the shop sells — and found "Tambah Jasa" under Pengaturan unnatural.
// Daftar Jasa (Phase 21, Task 21.3) therefore left /dashboard/settings and now
// lives beside the parts, as a tab. The old route redirects here (?tab=jasa).
//
// What changed from the old Pengaturan page, and why:
//   - No 7-price-column table. Each jasa shows its default price, and only the
//     classes whose OWN price differs, grouped by amount ("Sedan · MPV · SUV
//     Rp 40.000"). A class with no price of its own, or one equal to the
//     default, is charged the default and is not listed (specialPriceGroups).
//   - Add / edit in a pop-up, the same shape as Tambah Part. The class prices
//     sit behind "Harga berbeda untuk kelas tertentu" with a live preview.
//   - History and (de)activate behind a "⋯" menu, so nothing is cut off.
//   - 11 Dec 2026, same day: every price is a RupiahInput (components/form/),
//     "30.000" with a thousands separator, digits only, no spinner arrows.
//   - Three summary cards, the third counting vehicles with no usable Jenis
//     Bodi — they are charged the default price (Roadmap Open Decision #46).
//
// Unchanged: the backend and its API (no migration, no endpoint change); only
// the owner can add or change jasa (backend returns 403; here the controls are
// hidden until the server says can_edit); every change is logged.
import {
  ServiceItem, ServiceItemChange, ServiceItemPayload, VEHICLE_CLASSES, VehicleClass,
  normaliseVehicleClass, serviceItemsApi, vehiclesApi,
} from "@/lib/api/service";
import { AlertTriangle, History, Loader2, Pencil, Plus, Search, X } from "lucide-react";
import Link from "next/link";
import RupiahInput, { toRupiahValue } from "@/components/form/RupiahInput";
import { CSSProperties, FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";

// ── Money ─────────────────────────────────────────────────────────

function toNumber(value: string | number | null | undefined): number {
  const n = typeof value === "number" ? value : parseFloat(value ?? "");
  return Number.isFinite(n) ? n : 0;
}

// minimumFractionDigits pinned (Cheat Sheet §7): one browser engine otherwise
// prints "Rp100.000,00" for IDR whenever a maximum is set.
function formatRupiah(value: string | number): string {
  return new Intl.NumberFormat("id-ID", {
    style: "currency", currency: "IDR", minimumFractionDigits: 0, maximumFractionDigits: 0,
  }).format(toNumber(value));
}

function apiMessage(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { message?: string } } })?.response?.data;
  return data?.message || fallback;
}

// ── Special prices, grouped by amount ─────────────────────────────

export type PriceGroup = { classes: VehicleClass[]; price: number };

// Classes whose own price differs from the default, grouped by price, in
// VEHICLE_CLASSES order. Equal-to-default prices are left out on purpose:
// the customer pays the same either way, so listing them is noise.
export function specialPriceGroups(
  defaultPrice: string | number,
  classPrices: Partial<Record<VehicleClass, string | number | null>>,
): PriceGroup[] {
  const base = toNumber(defaultPrice);
  const groups: PriceGroup[] = [];
  for (const c of VEHICLE_CLASSES) {
    const raw = classPrices[c];
    if (raw === undefined || raw === null || String(raw).trim() === "") continue;
    const price = toNumber(raw);
    if (price === base) continue;
    const group = groups.find((g) => g.price === price);
    if (group) group.classes.push(c);
    else groups.push({ classes: [c], price });
  }
  return groups;
}

function PriceChips({ groups, emptyText }: { groups: PriceGroup[]; emptyText: string }) {
  if (groups.length === 0) {
    return <span style={{ color: "var(--steel)", fontSize: 13 }}>{emptyText}</span>;
  }
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
      {groups.map((g) => (
        <span key={g.price} style={{
          background: "var(--workshop-lt)", color: "var(--workshop)", borderRadius: 5,
          padding: "4px 9px", fontSize: 12.5, whiteSpace: "nowrap",
        }}>
          {g.classes.join(" · ")} <b className="mono" style={{ fontWeight: 600 }}>{formatRupiah(g.price)}</b>
        </span>
      ))}
    </div>
  );
}

// ── Form model ────────────────────────────────────────────────────

type PriceForm = {
  name: string;
  default_price: string;
  useClassPrices: boolean;
  class_prices: Record<VehicleClass, string>;
};

function toForm(item?: ServiceItem): PriceForm {
  const class_prices = Object.fromEntries(VEHICLE_CLASSES.map((c) => [c, ""])) as Record<VehicleClass, string>;
  if (item) {
    for (const c of VEHICLE_CLASSES) {
      const v = item.class_prices[c];
      class_prices[c] = toRupiahValue(v); // "40000.00" -> "40000"; never rounds a real decimal away
    }
  }
  return {
    name: item?.name ?? "",
    default_price: toRupiahValue(item?.default_price),
    useClassPrices: VEHICLE_CLASSES.some((c) => class_prices[c] !== ""),
    class_prices,
  };
}

function validate(form: PriceForm): string | null {
  if (!form.name.trim()) return "Nama jasa wajib diisi.";
  const dp = form.default_price.trim();
  if (dp === "") return "Harga default wajib diisi.";
  if (!Number.isFinite(Number(dp)) || Number(dp) < 0) return "Harga default harus angka 0 atau lebih.";
  if (form.useClassPrices) {
    for (const c of VEHICLE_CLASSES) {
      const v = form.class_prices[c].trim();
      if (v !== "" && (!Number.isFinite(Number(v)) || Number(v) < 0)) return `Harga ${c} harus angka 0 atau lebih.`;
    }
  }
  return null;
}

// Create sends only the filled classes. Edit sends EVERY class — null for an
// empty one — so clearing a box (or unticking the checkbox) really removes
// that class's own price on the server, instead of silently keeping it.
function toPayload(form: PriceForm, forCreate: boolean): ServiceItemPayload {
  const class_prices: Partial<Record<VehicleClass, number | null>> = {};
  for (const c of VEHICLE_CLASSES) {
    const v = form.useClassPrices ? form.class_prices[c].trim() : "";
    if (v !== "") class_prices[c] = Number(v);
    else if (!forCreate) class_prices[c] = null;
  }
  return { name: form.name.trim(), default_price: Number(form.default_price), class_prices };
}

// ── Modal shell (same overlay as the Spare Parts modals) ──────────

function Modal({ title, subtitle, onClose, width = 560, children }: {
  title: string; subtitle?: string; onClose: () => void; width?: number; children: ReactNode;
}) {
  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100, padding: 16 }}>
      <div role="dialog" aria-modal="true" aria-label={title} className="card"
        style={{ width, maxWidth: "100%", maxHeight: "88vh", overflowY: "auto", background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: subtitle ? 4 : 18 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>{title}</h2>
          <button type="button" onClick={onClose} aria-label="Tutup" style={{ background: "none", border: "none", display: "flex", padding: 6, cursor: "pointer" }}>
            <X size={18} />
          </button>
        </div>
        {subtitle && <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 18 }}>{subtitle}</p>}
        {children}
      </div>
    </div>
  );
}

// ── Tambah / Ubah Jasa ────────────────────────────────────────────

function ServiceItemFormModal({ item, onClose, onSaved }: {
  item?: ServiceItem; onClose: () => void; onSaved: () => void;
}) {
  const isEdit = Boolean(item);
  const [form, setForm] = useState<PriceForm>(() => toForm(item));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const preview = useMemo(
    () => specialPriceGroups(form.default_price, form.useClassPrices ? form.class_prices : {}),
    [form],
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const problem = validate(form);
    if (problem) { setError(problem); return; }
    setSaving(true); setError(null);
    try {
      if (item) await serviceItemsApi.update(item.id, toPayload(form, false));
      else await serviceItemsApi.create(toPayload(form, true));
      onSaved();
      onClose();
    } catch (err) {
      setError(apiMessage(err, isEdit ? "Gagal menyimpan perubahan." : "Gagal menyimpan jasa."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal title={isEdit ? "Ubah Jasa" : "Tambah Jasa"} onClose={onClose}>
      {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
      <form onSubmit={handleSubmit}>
        <div style={{ marginBottom: 14 }}>
          <label className="label" htmlFor="jasa-name">Nama Jasa</label>
          <input id="jasa-name" className="input" required value={form.name} disabled={saving}
            placeholder="mis. Tune-up" onChange={(e) => setForm({ ...form, name: e.target.value })} />
        </div>

        <div style={{ marginBottom: 14 }}>
          <label className="label" htmlFor="jasa-default">Harga Default</label>
          <RupiahInput id="jasa-default" required value={form.default_price} disabled={saving}
            placeholder="mis. 300.000" style={{ maxWidth: 240 }}
            onChange={(v) => setForm({ ...form, default_price: v })} />
          <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 4 }}>
            Dipakai untuk semua kelas kendaraan, kecuali yang diisi di bawah.
          </div>
        </div>

        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 600, marginBottom: 10, cursor: "pointer" }}>
          <input type="checkbox" checked={form.useClassPrices} disabled={saving}
            onChange={(e) => setForm({ ...form, useClassPrices: e.target.checked })} />
          Harga berbeda untuk kelas tertentu
        </label>

        {form.useClassPrices && (
          <div style={{ background: "var(--paper)", borderRadius: 6, padding: 12, marginBottom: 12 }}>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(140px, 1fr))", gap: 10 }}>
              {VEHICLE_CLASSES.map((c) => (
                <div key={c}>
                  <label htmlFor={`jasa-class-${c}`} style={{ display: "block", fontSize: 12, color: "var(--ink-soft)", marginBottom: 3 }}>{c}</label>
                  <RupiahInput id={`jasa-class-${c}`} value={form.class_prices[c]} disabled={saving} placeholder="= default"
                    onChange={(v) => setForm({ ...form, class_prices: { ...form.class_prices, [c]: v } })} />
                </div>
              ))}
            </div>
            <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 8 }}>
              Kosongkan kelas yang harganya sama dengan harga default.
            </div>
          </div>
        )}
        {isEdit && !form.useClassPrices && toForm(item).useClassPrices && (
          <div style={{ background: "var(--hazard-light)", color: "var(--ink)", padding: "8px 12px", borderRadius: 5, fontSize: 12.5, marginBottom: 12 }}>
            Semua harga khusus jasa ini akan dihapus saat disimpan — semua kelas memakai harga default.
          </div>
        )}

        <div style={{ marginBottom: 18 }}>
          <div style={{ fontSize: 12, color: "var(--steel)", marginBottom: 6 }}>Akan tampil di daftar sebagai:</div>
          <PriceChips groups={preview} emptyText="Sama untuk semua kelas" />
        </div>

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 10, borderTop: "1px solid var(--line)", paddingTop: 14 }}>
          <button type="button" className="btn-ghost" onClick={onClose} disabled={saving}>Batal</button>
          <button type="submit" className="btn-rust" disabled={saving} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            {saving && <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} />}
            {isEdit ? "Simpan Perubahan" : "Simpan Jasa"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

// ── Riwayat Perubahan ─────────────────────────────────────────────

function ServiceItemHistoryModal({ item, onClose }: { item: ServiceItem; onClose: () => void }) {
  const [changes, setChanges] = useState<ServiceItemChange[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    serviceItemsApi.history(item.id)
      .then(setChanges)
      .catch((err) => setError(apiMessage(err, "Gagal memuat riwayat.")));
  }, [item.id]);

  return (
    <Modal title="Riwayat Perubahan" subtitle={item.name} onClose={onClose} width={480}>
      {error ? (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13 }}>{error}</div>
      ) : changes === null ? (
        <div style={{ textAlign: "center", padding: 24 }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
      ) : changes.length === 0 ? (
        <div style={{ textAlign: "center", padding: 24, color: "var(--steel)", fontSize: 13 }}>Belum ada perubahan tercatat.</div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {changes.map((h) => (
            <div key={h.id} style={{ borderBottom: "1px solid var(--line)", paddingBottom: 10 }}>
              <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 6 }}>
                <span style={{ fontSize: 13, fontWeight: 600 }}>{h.field_label}</span>
                <span style={{ fontSize: 11, color: "var(--steel)" }}>
                  {new Date(h.changed_at).toLocaleString("id-ID", { dateStyle: "medium", timeStyle: "short" })}
                </span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13, marginBottom: 6, flexWrap: "wrap" }}>
                <span style={{ color: "var(--danger)", textDecoration: "line-through" }}>{h.old_value || "(kosong)"}</span>
                <span style={{ color: "var(--steel)" }}>→</span>
                <span style={{ color: "var(--workshop)", fontWeight: 600 }}>{h.new_value || "(kosong)"}</span>
              </div>
              <div style={{ fontSize: 11.5, color: "var(--steel)" }}>Diubah oleh {h.changed_by_name ?? "Sistem"}</div>
            </div>
          ))}
        </div>
      )}
    </Modal>
  );
}

// ── "⋯" row menu ──────────────────────────────────────────────────
// position: fixed from the button's own rect, so the table's overflow-x box
// can never clip it (an absolutely positioned menu on the last row would be).

function RowMenu({ item, canEdit, onHistory, onToggleActive }: {
  item: ServiceItem; canEdit: boolean; onHistory: () => void; onToggleActive: () => void;
}) {
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const MENU_WIDTH = 200;

  useEffect(() => {
    if (!pos) return;
    const close = (e: Event) => {
      const target = e.target as Node | null;
      if (target && (menuRef.current?.contains(target) || buttonRef.current?.contains(target))) return;
      setPos(null);
    };
    const closeNow = () => setPos(null);
    document.addEventListener("mousedown", close);
    window.addEventListener("scroll", closeNow, true);
    window.addEventListener("resize", closeNow);
    return () => {
      document.removeEventListener("mousedown", close);
      window.removeEventListener("scroll", closeNow, true);
      window.removeEventListener("resize", closeNow);
    };
  }, [pos]);

  const toggle = () => {
    if (pos) { setPos(null); return; }
    const r = buttonRef.current?.getBoundingClientRect();
    if (!r) return;
    setPos({ top: r.bottom + 4, left: Math.max(8, r.right - MENU_WIDTH) });
  };

  const choose = (action: () => void) => { setPos(null); action(); };

  const itemStyle: CSSProperties = {
    display: "flex", alignItems: "center", gap: 8, width: "100%", textAlign: "left",
    background: "none", border: "none", padding: "10px 14px", fontSize: 13.5, cursor: "pointer", color: "var(--ink)",
  };

  return (
    <>
      <button ref={buttonRef} type="button" className="btn-ghost" onClick={toggle}
        aria-label={`Lainnya untuk ${item.name}`} aria-haspopup="menu" aria-expanded={Boolean(pos)}
        style={{ fontSize: 12.5, padding: "6px 9px", display: "inline-flex", alignItems: "center" }}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
          <circle cx="5" cy="12" r="2" /><circle cx="12" cy="12" r="2" /><circle cx="19" cy="12" r="2" />
        </svg>
      </button>
      {pos && (
        <div ref={menuRef} role="menu" aria-label={`Menu ${item.name}`}
          onKeyDown={(e) => { if (e.key === "Escape") { setPos(null); buttonRef.current?.focus(); } }}
          style={{
            position: "fixed", top: pos.top, left: pos.left, width: MENU_WIDTH, zIndex: 90,
            background: "var(--paper-3)", border: "1px solid var(--line)", borderRadius: 6,
            boxShadow: "0 8px 22px rgba(23,24,26,0.16)", overflow: "hidden",
          }}>
          <button type="button" role="menuitem" style={itemStyle} onClick={() => choose(onHistory)}>
            <History size={14} /> Riwayat perubahan
          </button>
          {canEdit && (
            <button type="button" role="menuitem" onClick={() => choose(onToggleActive)}
              style={{ ...itemStyle, borderTop: "1px solid var(--line)", color: item.is_active ? "var(--danger)" : "var(--workshop)" }}>
              {item.is_active ? "Nonaktifkan" : "Aktifkan kembali"}
            </button>
          )}
        </div>
      )}
    </>
  );
}

// ── Summary cards ─────────────────────────────────────────────────

function StatCard({ label, value, tone = "plain", children }: {
  label: string; value: string | number; tone?: "plain" | "warn"; children?: ReactNode;
}) {
  const warn = tone === "warn";
  return (
    <div className="card" style={{
      padding: 16,
      background: warn ? "var(--hazard-light)" : undefined,
      borderColor: warn ? "var(--hazard)" : undefined,
    }}>
      <div style={{ fontSize: 11.5, color: warn ? "var(--ink-soft)" : "var(--steel)", textTransform: "uppercase", letterSpacing: "0.03em", marginBottom: 6 }}>{label}</div>
      <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
        <span className="mono" style={{ fontSize: 22, fontWeight: 700 }}>{value}</span>
        {children}
      </div>
    </div>
  );
}

// ── The panel ─────────────────────────────────────────────────────

export default function ServiceItemsPanel({ onCountChange }: {
  // Reports the number of ACTIVE jasa after every load, for the tab badge.
  onCountChange?: (activeCount: number) => void;
}) {
  const [items, setItems] = useState<ServiceItem[]>([]);
  const [loading, setLoading] = useState(true);
  // Safe default: no editing until the server confirms this user is the owner.
  const [canEdit, setCanEdit] = useState(false);
  const [showInactive, setShowInactive] = useState(false);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [formFor, setFormFor] = useState<ServiceItem | "new" | null>(null);
  const [historyFor, setHistoryFor] = useState<ServiceItem | null>(null);
  // null = still loading or unavailable (the card then shows "—", never a guess).
  const [vehiclesWithoutClass, setVehiclesWithoutClass] = useState<number | null>(null);

  const load = () => {
    setLoading(true);
    return serviceItemsApi.list({ includeInactive: showInactive })
      .then((res) => {
        setItems(res.results);
        setCanEdit(res.can_edit);
        onCountChange?.(res.results.filter((i) => i.is_active).length);
      })
      .catch((err) => setError(apiMessage(err, "Gagal memuat daftar jasa.")))
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, [showInactive]); // eslint-disable-line react-hooks/exhaustive-deps

  // Same rule the backend prices with (normalise_vehicle_class): blank or
  // off-list Jenis Bodi = no class = default price.
  useEffect(() => {
    vehiclesApi.list()
      .then((vs) => setVehiclesWithoutClass(vs.filter((v) => normaliseVehicleClass(v.body_style) === "").length))
      .catch(() => setVehiclesWithoutClass(null));
  }, []);

  const activeItems = useMemo(() => items.filter((i) => i.is_active), [items]);
  const withSpecialPrices = useMemo(
    () => activeItems.filter((i) => specialPriceGroups(i.default_price, i.class_prices).length > 0).length,
    [activeItems],
  );
  const visibleItems = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? items.filter((i) => i.name.toLowerCase().includes(q)) : items;
  }, [items, query]);

  const toggleActive = async (item: ServiceItem) => {
    const verb = item.is_active ? "Nonaktifkan" : "Aktifkan kembali";
    if (!window.confirm(`${verb} "${item.name}"?`)) return;
    setError(null);
    try {
      await serviceItemsApi.update(item.id, { is_active: !item.is_active });
      await load();
    } catch (err) {
      setError(apiMessage(err, "Gagal mengubah status."));
    }
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 18 }}>
        <p style={{ color: "var(--steel)", fontSize: 14 }}>
          {loading ? "Memuat…" : `${activeItems.length} jasa aktif`}
        </p>
        {canEdit && (
          <button className="btn-rust" onClick={() => { setError(null); setFormFor("new"); }}
            style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Plus size={16} /> Tambah Jasa
          </button>
        )}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12, marginBottom: 18 }}>
        <StatCard label="Jasa Aktif" value={loading ? "—" : activeItems.length} />
        <StatCard label="Punya Harga Khusus" value={loading ? "—" : withSpecialPrices} />
        <StatCard
          label="Kendaraan Tanpa Jenis Bodi"
          value={vehiclesWithoutClass ?? "—"}
          tone={vehiclesWithoutClass ? "warn" : "plain"}
        >
          {vehiclesWithoutClass ? (
            <Link href="/dashboard/vehicles" style={{ fontSize: 12.5, color: "var(--ink-soft)", textDecoration: "underline" }}>
              dikenakan harga default — lengkapi
            </Link>
          ) : vehiclesWithoutClass === 0 ? (
            <span style={{ fontSize: 12.5, color: "var(--steel)" }}>semua sudah lengkap</span>
          ) : null}
        </StatCard>
      </div>

      {!loading && !canEdit && (
        <div style={{ background: "var(--paper-3)", color: "var(--steel)", padding: "10px 14px", borderRadius: 6, fontSize: 13, marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
          <AlertTriangle size={15} /> Hanya pemilik bengkel yang bisa menambah atau mengubah jasa.
        </div>
      )}

      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "10px 14px", borderRadius: 5, fontSize: 13, marginBottom: 16 }}>
          {error}
        </div>
      )}

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: 12 }}>
        <label style={{ display: "flex", alignItems: "center", gap: 8, flex: "0 1 340px" }}>
          <span style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", clip: "rect(0 0 0 0)" }}>Cari jasa</span>
          <Search size={15} style={{ color: "var(--steel)", flexShrink: 0 }} aria-hidden="true" />
          <input className="input" type="search" value={query} placeholder="Cari jasa…"
            onChange={(e) => setQuery(e.target.value)} />
        </label>
        <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13, color: "var(--steel)", cursor: "pointer" }}>
          <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} />
          Tampilkan jasa nonaktif
        </label>
      </div>

      <div className="card" style={{ padding: 0, overflowX: "auto" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}>
            <Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} />
          </div>
        ) : items.length === 0 ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)", fontSize: 14 }}>
            Belum ada jasa.{canEdit ? " Klik “Tambah Jasa” untuk membuat yang pertama." : ""}
          </div>
        ) : visibleItems.length === 0 ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)", fontSize: 14 }}>
            Tidak ada jasa yang cocok dengan “{query.trim()}”.
          </div>
        ) : (
          <table className="data-table" style={{ minWidth: 720 }}>
            <thead>
              <tr>
                <th scope="col">Nama Jasa</th>
                <th scope="col" style={{ textAlign: "right" }}>Harga Default</th>
                <th scope="col">Harga Khusus per Kelas</th>
                <th scope="col">Status</th>
                <th scope="col"><span style={{ position: "absolute", width: 1, height: 1, overflow: "hidden", clip: "rect(0 0 0 0)" }}>Aksi</span></th>
              </tr>
            </thead>
            <tbody>
              {visibleItems.map((item) => (
                <tr key={item.id} style={{ opacity: item.is_active ? 1 : 0.55 }}>
                  <td style={{ fontWeight: 600 }}>{item.name}</td>
                  <td className="mono" style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatRupiah(item.default_price)}</td>
                  <td><PriceChips groups={specialPriceGroups(item.default_price, item.class_prices)} emptyText="Sama untuk semua kelas" /></td>
                  <td style={{ fontSize: 13, color: item.is_active ? "var(--workshop)" : "var(--steel)", fontWeight: 600 }}>
                    {item.is_active ? "Aktif" : "Nonaktif"}
                  </td>
                  <td>
                    <div style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                      {canEdit && (
                        <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 8px" }}
                          onClick={() => { setError(null); setFormFor(item); }}
                          title="Ubah Jasa" aria-label={`Ubah ${item.name}`}>
                          <Pencil size={13} />
                        </button>
                      )}
                      <RowMenu item={item} canEdit={canEdit}
                        onHistory={() => setHistoryFor(item)}
                        onToggleActive={() => toggleActive(item)} />
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <p style={{ fontSize: 12.5, color: "var(--steel)", marginTop: 10, maxWidth: 720 }}>
        Harga dipilih dari <b>Jenis Bodi</b> kendaraan. Kelas yang tidak tercantum memakai harga default.
      </p>

      {formFor && (
        <ServiceItemFormModal
          item={formFor === "new" ? undefined : formFor}
          onClose={() => setFormFor(null)}
          onSaved={() => { load(); }}
        />
      )}
      {historyFor && (
        <ServiceItemHistoryModal item={historyFor} onClose={() => setHistoryFor(null)} />
      )}
    </div>
  );
}
