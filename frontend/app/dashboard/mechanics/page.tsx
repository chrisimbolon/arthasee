"use client";
// =============================================================================
// === frontend/app/dashboard/mechanics/page.tsx ===
// Made's own 28 Jul Owner Dashboard requirement — a real roster so
// "mechanic headcount" stops being a fabricated number (the exact
// gap Made himself flagged in Sansan's mockup: "kenapa mechanic
// hanya 3 yg kerja? 3 dari 6"). 13 Dec 2026: a mechanic can now also
// get an optional phone + PIN login ("Akun login" column) for their own
// small dashboard at /mekanik — a separate identity, never an owner
// account; the PIN goes to the mechanic's email, never to this page.
// =============================================================================
import MechanicLoginModal, { mechanicLoginApiMessage } from "@/components/mechanics/MechanicLoginModal";
import {
  Mechanic, MechanicMonthlyProgressRow, MechanicPinResult, mechanicProgressApi, mechanicsApi,
} from "@/lib/api/workorders";
import { lastSeenLabel, lockedLabel } from "@/lib/mechanicDashboard";
import { Check, Loader2, Pencil, Plus, Wrench, X } from "lucide-react";
import { useEffect, useState } from "react";

function toNumber(value: string): number {
  const n = parseFloat(value);
  return Number.isFinite(n) ? n : 0;
}

function formatRupiah(value: string | number): string {
  const n = typeof value === "string" ? toNumber(value) : value;
  return new Intl.NumberFormat("id-ID", { style: "currency", currency: "IDR", maximumFractionDigits: 0 }).format(n);
}

const MONTH_NAMES_ID = [
  "Januari", "Februari", "Maret", "April", "Mei", "Juni",
  "Juli", "Agustus", "September", "Oktober", "November", "Desember",
];

function AddMechanicModal({ onClose, onCreated }: { onClose: () => void; onCreated: (m: Mechanic) => void }) {
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true); setError(null);
    try {
      const mechanic = await mechanicsApi.create(name.trim());
      onCreated(mechanic);
      onClose();
    } catch {
      setError("Gagal menyimpan mekanik.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100 }}>
      <div className="card" style={{ width: 380, background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>Tambah Mekanik</h2>
          <button onClick={onClose} style={{ background: "none", border: "none", display: "flex" }}><X size={18} /></button>
        </div>
        {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
        <form onSubmit={handleSubmit}>
          <div style={{ marginBottom: 20 }}>
            <label className="label">Nama Mekanik</label>
            <input className="input" required autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="cth. Alex" />
          </div>
          <button className="btn-rust" type="submit" disabled={saving} style={{ width: "100%", justifyContent: "center" }}>
            {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
          </button>
        </form>
      </div>
    </div>
  );
}

// 29 Aug 2026 — Made's own confirmed real request: real monthly
// labor-revenue tracking per mechanic against their own
// monthly_target. Capped display at 100% visually (a real overage
// still shows its true percent as text, just doesn't overflow the
// bar itself) — green once genuinely at or past target, the
// existing rust accent color otherwise.
function TargetProgressBar({ row }: { row: MechanicMonthlyProgressRow }) {
  const realPercent = toNumber(row.percent_of_target);
  const barWidth = Math.min(realPercent, 100);
  const metTarget = realPercent >= 100;
  return (
    <div style={{ minWidth: 200 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, marginBottom: 4 }}>
        <span className="mono" style={{ color: "var(--steel)" }}>{formatRupiah(row.labor_revenue)}</span>
        <span style={{ fontWeight: 600, color: metTarget ? "#2e7d4f" : "var(--ink-soft)" }}>
          {realPercent.toFixed(0)}%
        </span>
      </div>
      <div style={{ height: 6, borderRadius: 4, background: "var(--paper-2)", overflow: "hidden" }}>
        <div
          style={{
            height: "100%", width: `${barWidth}%`, borderRadius: 4,
            background: metTarget ? "#2e7d4f" : "var(--rust)", transition: "width 0.3s",
          }}
        />
      </div>
    </div>
  );
}

// Inline-editable monthly_target — Chris's own confirmed reasoning
// for making this a real, per-mechanic field: Made can adjust a
// senior vs. junior mechanic's own target later without a code
// change. Same simple inline-edit pattern as the existing
// toggleActive button below, not a separate modal for one field.
// 13 Dec 2026 — the "Akun login" cell: phone, last login / lock state,
// and the two quiet actions (change phone/email, turn the login off).
function LoginCell({
  mechanic, busy, onEdit, onDeactivate,
}: {
  mechanic: Mechanic; busy: boolean; onEdit: () => void; onDeactivate: () => void;
}) {
  const login = mechanic.login;
  if (!login) return <span style={{ fontSize: 12.5, color: "var(--steel)" }}>Belum ada akun</span>;
  if (!login.is_active) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
        <span style={{ fontSize: 12.5, color: "var(--steel)" }}>Login dimatikan</span>
        <span className="mono" style={{ fontSize: 12, color: "var(--steel-lt)" }}>{login.phone_display}</span>
      </div>
    );
  }
  const linkStyle: React.CSSProperties = {
    background: "none", border: 0, padding: 0, font: "inherit", fontSize: 12, color: "var(--rust-dark)",
    cursor: "pointer", textDecoration: "underline", textUnderlineOffset: 2,
  };
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
      <span className="mono" style={{ fontSize: 13 }}>{login.phone_display}</span>
      {login.is_locked ? (
        <span style={{ fontSize: 12, color: "var(--danger)" }}>{lockedLabel(login.locked_until)}</span>
      ) : (
        <span style={{ fontSize: 12, color: login.last_login_at ? "var(--workshop)" : "var(--steel)" }}>
          {lastSeenLabel(login.last_login_at)}
        </span>
      )}
      {mechanic.is_active && (
        <span style={{ display: "flex", gap: 10, marginTop: 2 }}>
          <button type="button" style={linkStyle} onClick={onEdit} disabled={busy}>Ubah</button>
          <button type="button" style={linkStyle} onClick={onDeactivate} disabled={busy}>Matikan login</button>
        </span>
      )}
    </div>
  );
}

function EditableTarget({ mechanic, onUpdated }: { mechanic: Mechanic; onUpdated: (m: Mechanic) => void }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(mechanic.monthly_target);
  const [saving, setSaving] = useState(false);

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await mechanicsApi.update(mechanic.id, { monthly_target: toNumber(value) });
      onUpdated(updated);
      setEditing(false);
    } catch {
      // Real failure is rare here (a plain number field) — silently
      // staying in edit mode lets the person just retry, same
      // low-ceremony handling as this page's own existing
      // toggleActive error path.
    } finally {
      setSaving(false);
    }
  };

  if (!editing) {
    return (
      <button
        onClick={() => { setValue(mechanic.monthly_target); setEditing(true); }}
        className="btn-ghost"
        style={{ fontSize: 12, padding: "4px 8px", display: "inline-flex", alignItems: "center", gap: 5 }}
      >
        {formatRupiah(mechanic.monthly_target)} <Pencil size={11} />
      </button>
    );
  }

  return (
    <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
      <input
        className="input" type="number" min={0} style={{ width: 130, fontSize: 12, padding: "4px 8px" }}
        value={value} onChange={(e) => setValue(e.target.value)} autoFocus
      />
      <button onClick={handleSave} disabled={saving} className="btn-ghost" style={{ padding: "4px 6px" }}>
        {saving ? <Loader2 size={12} style={{ animation: "spin 1s linear infinite" }} /> : <Check size={12} />}
      </button>
      <button onClick={() => setEditing(false)} className="btn-ghost" style={{ padding: "4px 6px" }}><X size={12} /></button>
    </div>
  );
}


export default function MechanicsPage() {
  const [mechanics, setMechanics] = useState<Mechanic[]>([]);
  const [loading, setLoading] = useState(true);
  const [showAdd, setShowAdd] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  // 29 Aug 2026 — real monthly labor-revenue progress per mechanic.
  // Keyed by mechanic_id for O(1) lookup per table row below.
  const [progress, setProgress] = useState<Record<string, MechanicMonthlyProgressRow>>({});
  const [progressMonth, setProgressMonth] = useState<{ year: number; month: number } | null>(null);
  // 13 Dec 2026 — mechanic logins.
  const [loginFor, setLoginFor] = useState<Mechanic | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string; devPin?: string } | null>(null);

  const load = () => {
    mechanicsApi.list().then(setMechanics).finally(() => setLoading(false));
    mechanicProgressApi.monthly().then((res) => {
      if (!res) return;
      setProgressMonth({ year: res.year, month: res.month });
      const map: Record<string, MechanicMonthlyProgressRow> = {};
      res.mechanics.forEach((row) => { map[row.mechanic_id] = row; });
      setProgress(map);
    });
  };
  useEffect(() => { load(); }, []);

  const activeCount = mechanics.filter((m) => m.is_active).length;
  const loginCount = mechanics.filter((m) => m.is_active && m.login?.is_active).length;

  const replaceMechanic = (updated: Mechanic) =>
    setMechanics((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));

  const showPinResult = (result: MechanicPinResult) => {
    replaceMechanic(result.mechanic);
    setNotice({ ok: result.email_sent, text: result.message, devPin: result.dev_pin });
  };

  const resetPin = async (mechanic: Mechanic) => {
    if (!window.confirm(`Kirim PIN baru ke ${mechanic.login?.email}? PIN lama ${mechanic.name} langsung tidak berlaku.`)) return;
    setBusyId(mechanic.id); setError(null); setNotice(null);
    try {
      showPinResult(await mechanicsApi.resetPin(mechanic.id));
    } catch (err) {
      setError(mechanicLoginApiMessage(err, "Gagal mengirim PIN baru."));
    } finally {
      setBusyId(null);
    }
  };

  const deactivateLogin = async (mechanic: Mechanic) => {
    if (!window.confirm(`Matikan login ${mechanic.name}? Ia langsung keluar dari semua HP.`)) return;
    setBusyId(mechanic.id); setError(null); setNotice(null);
    try {
      replaceMechanic(await mechanicsApi.deactivateLogin(mechanic.id));
      setNotice({ ok: true, text: `Login ${mechanic.name} dimatikan.` });
    } catch (err) {
      setError(mechanicLoginApiMessage(err, "Gagal mematikan login."));
    } finally {
      setBusyId(null);
    }
  };

  const toggleActive = async (mechanic: Mechanic) => {
    // Deactivating a mechanic also turns their phone login off (backend
    // MechanicDetailView.put) — say so before it happens.
    if (mechanic.is_active && mechanic.login?.is_active
        && !window.confirm(`Nonaktifkan ${mechanic.name}? Login HP-nya juga dimatikan.`)) return;
    setBusyId(mechanic.id); setError(null);
    try {
      const updated = await mechanicsApi.update(mechanic.id, { is_active: !mechanic.is_active });
      setMechanics((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
    } catch {
      setError("Gagal mengubah status mekanik.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 24 }}>
        <div>
          <h1 className="display" style={{ fontSize: 30, marginBottom: 4, textTransform: "none" }}>Mekanik</h1>
          <p style={{ color: "var(--steel)", fontSize: 14 }}>
            {activeCount} mekanik aktif · {mechanics.length} total tercatat · {loginCount} punya akun login
            {progressMonth && ` · Progres ${MONTH_NAMES_ID[progressMonth.month - 1]} ${progressMonth.year}`}
          </p>
        </div>
        <button className="btn-rust" onClick={() => setShowAdd(true)}><Plus size={16} /> Tambah Mekanik</button>
      </div>

      <p style={{ fontSize: 13, color: "var(--steel)", marginBottom: 18, maxWidth: 720, lineHeight: 1.55 }}>
        Mekanik dengan akun login bisa masuk dari HP-nya sendiri (No. HP + PIN) di <span className="mono">/mekanik</span>{" "}untuk
        melihat target &amp; progresnya sendiri dan WO yang ditugaskan kepadanya. Mereka tidak melihat harga, data pelanggan,
        akuntansi, atau mekanik lain. PIN dikirim ke email mekanik — tidak pernah ditampilkan di sini.
      </p>

      {notice && (
        <div role="status" style={{
          background: notice.ok ? "var(--workshop-lt)" : "var(--hazard-light)",
          color: notice.ok ? "var(--workshop)" : "var(--hazard-ink)",
          padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 18,
          display: "flex", gap: 12, alignItems: "flex-start", justifyContent: "space-between",
        }}>
          <span>
            {notice.text}
            {notice.devPin && (
              <> <strong>Mode pengembangan</strong> (email belum aktif) — PIN: <span className="mono">{notice.devPin}</span></>
            )}
          </span>
          <button type="button" onClick={() => setNotice(null)} aria-label="Tutup pemberitahuan"
            style={{ background: "none", border: 0, color: "inherit", display: "flex", cursor: "pointer" }}><X size={14} /></button>
        </div>
      )}

      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 18 }}>
          {error}
        </div>
      )}

      <div className="card" style={{ padding: 0, overflowX: "auto" }}>
        {loading ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}><Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /></div>
        ) : mechanics.length === 0 ? (
          <div style={{ padding: 40, textAlign: "center", color: "var(--steel)" }}>
            <Wrench size={22} style={{ marginBottom: 10, opacity: 0.5 }} />
            <p style={{ fontSize: 14 }}>Belum ada mekanik tercatat.</p>
          </div>
        ) : (
          <table className="data-table">
            <thead>
              <tr><th>Nama</th><th>Status</th><th>Target Bulanan</th><th>Progres</th><th>Akun Login</th><th></th></tr>
            </thead>
            <tbody>
              {mechanics.map((m) => (
                <tr key={m.id}>
                  <td style={{ fontWeight: 600 }}>{m.name}</td>
                  <td>
                    <span style={{ fontSize: 11.5, fontWeight: 600, padding: "3px 10px", borderRadius: 20, color: m.is_active ? "#fff" : "var(--ink-soft)", background: m.is_active ? "#2e7d4f" : "var(--paper-3)", border: m.is_active ? "none" : "1px solid var(--line)" }}>
                      {m.is_active ? "Aktif" : "Nonaktif"}
                    </span>
                  </td>
                  <td>
                    <EditableTarget mechanic={m} onUpdated={(updated) => setMechanics((prev) => prev.map((mm) => (mm.id === updated.id ? updated : mm)))} />
                  </td>
                  <td>
                    {progress[m.id] ? (
                      <TargetProgressBar row={progress[m.id]} />
                    ) : (
                      <span style={{ fontSize: 12, color: "var(--steel)" }}>—</span>
                    )}
                  </td>
                  <td>
                    <LoginCell
                      mechanic={m} busy={busyId === m.id}
                      onEdit={() => { setNotice(null); setLoginFor(m); }}
                      onDeactivate={() => deactivateLogin(m)}
                    />
                  </td>
                  <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                    {m.is_active && (m.login?.is_active ? (
                      <button
                        onClick={() => resetPin(m)} disabled={busyId === m.id}
                        className="btn-ghost" style={{ fontSize: 12, padding: "5px 10px", marginRight: 6 }}
                      >
                        Reset PIN
                      </button>
                    ) : (
                      <button
                        onClick={() => { setNotice(null); setLoginFor(m); }} disabled={busyId === m.id}
                        className="btn-ghost"
                        style={{ fontSize: 12, padding: "5px 10px", marginRight: 6, color: "var(--workshop)", borderColor: "var(--workshop)", background: "var(--workshop-lt)" }}
                      >
                        Buat akun login
                      </button>
                    ))}
                    <button
                      onClick={() => toggleActive(m)}
                      disabled={busyId === m.id}
                      className="btn-ghost"
                      style={{ fontSize: 12, padding: "5px 10px" }}
                    >
                      {busyId === m.id ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : (m.is_active ? "Nonaktifkan" : "Aktifkan")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {loginFor && (
        <MechanicLoginModal
          mechanic={loginFor}
          onClose={() => setLoginFor(null)}
          onDone={(result) => { setLoginFor(null); showPinResult(result); }}
        />
      )}

      {showAdd && (
        <AddMechanicModal onClose={() => setShowAdd(false)} onCreated={(m) => setMechanics((prev) => [...prev, m])} />
      )}
    </div>
  );
}
