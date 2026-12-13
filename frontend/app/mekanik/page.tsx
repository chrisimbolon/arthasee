"use client";
// =============================================================================
// === frontend/app/mekanik/page.tsx ===
// =============================================================================
// 13 Dec 2026 — the mechanic's own dashboard, on their own phone. Only
// the essentials (Chris + Pak Made): this month's target and progress
// (the same number the owner sees on the Mekanik page), how many jobs
// are done / in progress, the Work Orders assigned to them, and
// changing their own PIN. Nothing about prices, customers or other
// mechanics — the backend never sends any of it (apps/workorders/
// mechanic_views.py MechanicMeView).
import { MechanicApiError, MechanicDashboard, mechanicPortalApi, mechanicTokenStorage } from "@/lib/api/mechanicPortal";
import { formatRupiah, jobRoleLabel, statusTone, summarizeTarget } from "@/lib/mechanicDashboard";
import { newPinProblem, pinInput } from "@/lib/mechanicPhone";
import { Camera, ChevronDown, ChevronUp, KeyRound, Loader2, LogOut, RefreshCw, Wrench } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

const sectionLabel: React.CSSProperties = {
  fontSize: 12, fontWeight: 600, letterSpacing: 0.8, textTransform: "uppercase", color: "var(--steel)",
};
const tile: React.CSSProperties = {
  background: "var(--paper-3)", border: "1px solid var(--paper-2)", borderRadius: 12,
};

function TargetCard({ data }: { data: MechanicDashboard }) {
  const s = summarizeTarget(data.target);
  return (
    <section aria-label="Target bulan ini" style={{ ...tile, padding: "14px 16px", display: "flex", flexDirection: "column", gap: 8 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
        <span style={sectionLabel}>{s.title}</span>
        <span className="mono" style={{ fontSize: 13, color: "var(--steel)" }}>{s.daysLeftLabel}</span>
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
        <span className="mono" style={{ fontSize: 24, fontWeight: 600 }}>{formatRupiah(data.target.labor_revenue)}</span>
        <span className="mono" style={{ fontSize: 18, fontWeight: 600, color: s.met ? "var(--workshop)" : "var(--ink-soft)" }}>{s.percent}%</span>
      </div>
      <div style={{ height: 10, background: "var(--paper-2)", borderRadius: 5, overflow: "hidden" }}
        role="progressbar" aria-valuenow={s.percent} aria-valuemin={0} aria-valuemax={100}>
        <div style={{ height: "100%", width: `${s.barWidth}%`, background: s.met ? "var(--workshop)" : "var(--rust)", transition: "width 0.3s" }} />
      </div>
      <div style={{ fontSize: 13, color: "var(--steel)" }}>
        dari <span className="mono">{formatRupiah(data.target.monthly_target)}</span>
        {s.met
          ? <> · <span style={{ color: "var(--workshop)", fontWeight: 600 }}>target tercapai</span></>
          : <> · kurang <span className="mono" style={{ color: "var(--ink)" }}>{formatRupiah(s.remaining)}</span></>}
      </div>
      <div style={{ fontSize: 12, color: "var(--steel)" }}>Dihitung dari jasa pada WO yang sudah selesai dan ditagih bulan ini.</div>
    </section>
  );
}

function JobCard({ job }: { job: MechanicDashboard["jobs"][number] }) {
  const tone = statusTone(job.status);
  const role = jobRoleLabel(job.is_responsible, job.my_stages);
  return (
    <div style={{ ...tile, padding: "12px 14px", display: "flex", alignItems: "center", gap: 10 }}>
    <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 4 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
        <span className="mono" style={{ fontSize: 19, fontWeight: 600 }}>{job.plate_number}</span>
        <span style={{ fontSize: 10.5, fontWeight: 600, letterSpacing: 0.6, textTransform: "uppercase", padding: "3px 8px", borderRadius: 999, background: tone.bg, color: tone.ink }}>
          {job.status_label}
        </span>
      </div>
      <div style={{ fontSize: 13, color: "var(--steel)" }}>
        {job.vehicle_model || "—"} · <span className="mono">WO #{job.number}</span>
      </div>
      {role && <div style={{ fontSize: 12.5, color: "var(--ink-soft)" }}>{role}</div>}
    </div>
    {/* 13 Dec 2026 — Work Order photos */}
    <Link href={`/mekanik/foto?wo=${job.id}`} aria-label={`Foto untuk ${job.plate_number}`}
      style={{ minWidth: 56, minHeight: 56, borderRadius: 10, background: "var(--rust-light)", color: "var(--rust-dark)", textDecoration: "none",
        display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 2, fontSize: 12, fontWeight: 600, flex: "0 0 auto", padding: "0 8px" }}>
      <Camera size={20} />
      {job.photo_count > 0 ? `${job.photo_count} foto` : "Foto"}
    </Link>
    </div>
  );
}

function ChangePinPanel() {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null); setDone(null);
    if (current.length !== 6) { setError("Isi PIN lama (6 angka)."); return; }
    const problem = newPinProblem(next);
    if (problem) { setError(problem); return; }
    if (next !== confirm) { setError("Ulangi PIN baru — keduanya belum sama."); return; }
    setSaving(true);
    try {
      const message = await mechanicPortalApi.changePin(current, next);
      setDone(`${message} HP lain yang masih masuk dengan PIN lama otomatis keluar.`);
      setCurrent(""); setNext(""); setConfirm("");
    } catch (err) {
      setError(err instanceof MechanicApiError ? err.message : "Gagal mengganti PIN.");
    } finally {
      setSaving(false);
    }
  };

  const pinField = (id: string, label: string, value: string, set: (v: string) => void, autoComplete: string) => (
    <div>
      <label className="label" htmlFor={id}>{label}</label>
      <input id={id} className="input mono" type="password" inputMode="numeric" autoComplete={autoComplete}
        value={value} onChange={(e) => set(pinInput(e.target.value))} maxLength={6}
        style={{ width: "100%", height: 46, fontSize: 18, letterSpacing: 5 }} />
    </div>
  );

  return (
    <section style={{ ...tile, padding: 0 }}>
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
        style={{ width: "100%", minHeight: 48, padding: "0 16px", display: "flex", alignItems: "center", gap: 10, background: "none", border: 0, font: "inherit", fontSize: 15, fontWeight: 600, color: "var(--ink)", cursor: "pointer" }}>
        <KeyRound size={18} /> Ganti PIN
        <span style={{ marginLeft: "auto", display: "flex" }}>{open ? <ChevronUp size={18} /> : <ChevronDown size={18} />}</span>
      </button>
      {open && (
        <form onSubmit={submit} style={{ padding: "0 16px 16px", display: "flex", flexDirection: "column", gap: 12 }}>
          {pinField("pin-current", "PIN lama", current, setCurrent, "current-password")}
          {pinField("pin-new", "PIN baru (6 angka)", next, setNext, "new-password")}
          {pinField("pin-confirm", "Ulangi PIN baru", confirm, setConfirm, "new-password")}
          {error && <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 8, fontSize: 13.5 }}>{error}</div>}
          {done && <div role="status" style={{ background: "var(--workshop-lt)", color: "var(--workshop)", padding: "9px 12px", borderRadius: 8, fontSize: 13.5 }}>{done}</div>}
          <button className="btn-rust" type="submit" disabled={saving} style={{ justifyContent: "center", height: 46 }}>
            {saving ? <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan PIN baru"}
          </button>
        </form>
      )}
    </section>
  );
}

export default function MechanicDashboardPage() {
  const router = useRouter();
  const [data, setData] = useState<MechanicDashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (quiet = false) => {
    if (!mechanicTokenStorage.get()) { router.replace("/mekanik/login"); return; }
    if (quiet) setRefreshing(true);
    try {
      setData(await mechanicPortalApi.me());
      setError(null);
    } catch (err) {
      if (err instanceof MechanicApiError && err.status === 401) { router.replace("/mekanik/login"); return; }
      setError(err instanceof MechanicApiError ? err.message : "Gagal memuat data.");
    } finally {
      setLoading(false); setRefreshing(false);
    }
  }, [router]);

  useEffect(() => { load(); }, [load]);

  // Coming back to the app (switching from the camera, WhatsApp...)
  // refreshes the list, so a job the owner just assigned shows up.
  useEffect(() => {
    const onVisible = () => { if (document.visibilityState === "visible") load(true); };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [load]);

  const logout = () => { mechanicPortalApi.logout(); router.replace("/mekanik/login"); };

  return (
    <div style={{ minHeight: "100vh", background: "var(--paper)", display: "flex", justifyContent: "center" }}>
      <div style={{ width: "100%", maxWidth: 480, display: "flex", flexDirection: "column" }}>
        <header style={{ background: "var(--workshop)", color: "#fff", padding: "16px 16px 14px", display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13, opacity: 0.85, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
              {data?.organization.name ?? " "}
            </div>
            <h1 style={{ fontSize: 21, fontWeight: 700 }}>{data ? `Halo, ${data.mechanic.name}` : "Memuat…"}</h1>
          </div>
          <button type="button" onClick={logout}
            style={{ height: 40, padding: "0 12px", borderRadius: 8, border: 0, background: "rgba(255,255,255,0.14)", color: "#fff", font: "inherit", fontSize: 13.5, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
            <LogOut size={15} /> Keluar
          </button>
        </header>

        <main style={{ padding: "14px 16px 28px", display: "flex", flexDirection: "column", gap: 12 }}>
          {loading ? (
            <div style={{ padding: 48, textAlign: "center", color: "var(--steel)" }}>
              <Loader2 size={22} style={{ animation: "spin 1s linear infinite" }} />
            </div>
          ) : error && !data ? (
            <div style={{ ...tile, padding: 20, textAlign: "center", display: "flex", flexDirection: "column", gap: 12, alignItems: "center" }}>
              <p style={{ fontSize: 14 }}>{error}</p>
              <button className="btn-ghost" onClick={() => load()} style={{ minHeight: 44 }}><RefreshCw size={15} /> Coba lagi</button>
            </div>
          ) : data && (
            <>
              <TargetCard data={data} />

              <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: 10 }}>
                <div style={{ ...tile, padding: "10px 14px" }}>
                  <div className="mono" style={{ fontSize: 22, fontWeight: 600 }}>{data.counts.done_this_month}</div>
                  <div style={{ fontSize: 13, color: "var(--steel)" }}>WO selesai bulan ini</div>
                </div>
                <div style={{ ...tile, padding: "10px 14px" }}>
                  <div className="mono" style={{ fontSize: 22, fontWeight: 600 }}>{data.counts.in_progress}</div>
                  <div style={{ fontSize: 13, color: "var(--steel)" }}>Sedang dikerjakan</div>
                </div>
              </div>

              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", paddingTop: 4 }}>
                <span style={sectionLabel}>Pekerjaan saya</span>
                <button type="button" onClick={() => load(true)} disabled={refreshing} aria-label="Perbarui daftar pekerjaan"
                  style={{ minHeight: 36, padding: "0 8px", background: "none", border: 0, color: "var(--rust-dark)", font: "inherit", fontSize: 13, fontWeight: 600, display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
                  <RefreshCw size={14} style={refreshing ? { animation: "spin 1s linear infinite" } : undefined} /> Perbarui
                </button>
              </div>
              {error && <div role="alert" style={{ fontSize: 13, color: "var(--danger)" }}>{error}</div>}

              {data.jobs.length === 0 ? (
                <div style={{ ...tile, padding: 24, textAlign: "center", color: "var(--steel)" }}>
                  <Wrench size={22} style={{ opacity: 0.5, marginBottom: 8 }} />
                  <p style={{ fontSize: 14 }}>Belum ada pekerjaan yang ditugaskan ke Anda.</p>
                </div>
              ) : (
                data.jobs.map((job) => <JobCard key={job.id} job={job} />)
              )}
              {data.counts.in_progress > data.jobs.length && (
                <p style={{ fontSize: 12.5, color: "var(--steel)" }}>
                  Menampilkan {data.jobs.length} dari {data.counts.in_progress} pekerjaan.
                </p>
              )}

              <div style={{ height: 8 }} />
              <ChangePinPanel />
            </>
          )}
        </main>
      </div>
    </div>
  );
}
