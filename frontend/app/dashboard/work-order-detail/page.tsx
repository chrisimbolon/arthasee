"use client";
// =============================================================================
// === frontend/app/dashboard/work-order-detail/page.tsx ===
// Same query-param pattern as vehicle-detail/invoice-detail — static
// export needs every route's HTML identical regardless of ?id= value.
// =============================================================================
import { useActionItems } from "@/components/layout/ActionItemsContext";
import WorkOrderPhotosPanel from "@/components/photos/WorkOrderPhotosPanel";
import ReadinessBlockNotice from "@/components/readiness/ReadinessBlockNotice";
import JasaSearchInput from "@/components/service/JasaSearchInput";
import Sheet, { SheetError, sheetErrorFrom, SheetErrorValue } from "@/components/ui/Sheet";
import { Part, ServiceItem, partsApi, serviceItemsApi } from "@/lib/api/service";
import { TrackingLink, trackingLinksApi } from "@/lib/api/tracking";
import {
  Mechanic,
  mechanicsApi,
  WorkOrder,
  WorkOrderJobLine,
  workOrderJobLinesApi, workOrderMaterialLinesApi, workOrdersApi,
  WorkOrderStage,
  workOrderStagesApi,
  WorkOrderStatus,
} from "@/lib/api/workorders";
import { todayISO } from "@/lib/format";
import { ReadinessBlockedError, readinessBlockFromError } from "@/lib/readiness";
import { AlertTriangle, ArrowLeft, Camera, Check, Copy, Download, Link2, Loader2, Pencil, Plus, Printer, Trash2, XCircle } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

const STATUS_LABEL: Record<WorkOrderStatus, string> = {
  OPEN: "Terbuka", IN_PROGRESS: "Dikerjakan", QC: "Pemeriksaan Kualitas", DONE: "Selesai", CANCELLED: "Dibatalkan",
};
const STATUS_COLOR: Record<WorkOrderStatus, string> = {
  // Same muted slate-blue as vehicle-detail and active-jobs' own
  // OPEN status badges — kept identical across all three so
  // "Terbuka" reads as one consistent color everywhere, not
  // different shades depending on which screen it's shown on.
  OPEN: "#4a6d94", IN_PROGRESS: "var(--rust)", QC: "#b5860b", DONE: "#2e7d4f", CANCELLED: "var(--danger)",
};
const OPEN_STATUSES: WorkOrderStatus[] = ["OPEN", "IN_PROGRESS", "QC"];

// Deliberately includes the clock time, not just the date — Made's
// own request was specifically "jam mulai dikerjakan" (the hour work
// started), so a date-only display would miss the actual point of
// asking for this at all.
function formatDateTimeWithClock(iso: string) {
  const d = new Date(iso);
  const datePart = d.toLocaleDateString("id-ID", { day: "numeric", month: "long", year: "numeric" });
  const timePart = d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
  return `${datePart}, ${timePart}`;
}

// Shorter form for stage cards, where a start AND complete time may
// both show side by side — the full month name would crowd the row.
function formatCompactDateTime(iso: string) {
  const d = new Date(iso);
  const datePart = d.toLocaleDateString("id-ID", { day: "numeric", month: "short" });
  const timePart = d.toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
  return `${datePart}, ${timePart}`;
}

// Chris's own catch, 5 Aug — caught live in production: individual
// job lines had real started_at/completed_at on the backend (Option
// B) but nothing displayed them anywhere on THIS page — only the
// parent stage's own time showed. Time-only, no date — a job line
// always shares its stage's day, so repeating the date on every row
// would just be visual noise. Matches the customer-facing
// TrackingCard's own formatTime exactly, same HH.MM shape.
function formatTimeOnly(iso: string) {
  return new Date(iso).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" });
}

function IntakeCard({ wo, mechanics, onUpdated }: { wo: WorkOrder; mechanics: Mechanic[]; onUpdated: () => void }) {
  const editable = OPEN_STATUSES.includes(wo.status);
  const [form, setForm] = useState({
    odometer_km_intake: wo.odometer_km_intake?.toString() ?? "",
    received_by: wo.received_by,
    notes: wo.notes,
    assigned_to: wo.assigned_to ?? "",
  });
  const [saving, setSaving] = useState(false);
  const [error, setError]   = useState<string | null>(null);

  // Chris's own catch, 5 Aug — caught live in production: form only
  // ever initializes from `wo` ONCE, on mount, and never re-syncs.
  // Picking a mechanic in the dropdown below updates this LOCAL
  // state immediately (so the select visually shows the pick), but
  // wo.assigned_to itself — the field WorkOrder.close()'s own hard
  // block actually checks — stays whatever it was until "Simpan" is
  // genuinely clicked. A selected-but-unsaved mechanic and a real,
  // persisted one are visually IDENTICAL in the dropdown otherwise —
  // this is what makes that distinction actually visible.
  const hasUnsavedMechanicChange = form.assigned_to !== (wo.assigned_to ?? "");
  const hasAnyUnsavedChange =
    hasUnsavedMechanicChange ||
    form.odometer_km_intake !== (wo.odometer_km_intake?.toString() ?? "") ||
    form.received_by !== wo.received_by ||
    form.notes !== wo.notes;

  const handleSave = async () => {
    setSaving(true); setError(null);
    try {
      await workOrdersApi.update(wo.id, {
        odometer_km_intake: form.odometer_km_intake ? Number(form.odometer_km_intake) : undefined,
        received_by: form.received_by,
        notes: form.notes,
        assigned_to: form.assigned_to || null,
      });
      onUpdated();
    } catch {
      setError("Gagal menyimpan detail intake.");
    } finally {
      setSaving(false);
    }
  };

  if (!editable) {
    return (
      <div className="card" style={{ marginBottom: 20 }}>
        <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 10 }}>Detail Intake</div>
        <div className="wod-grid-4">
          <div><div style={{ fontSize: 11.5, color: "var(--steel)" }}>KM Saat Masuk</div><div className="mono">{wo.odometer_km_intake ?? "—"}</div></div>
          <div><div style={{ fontSize: 11.5, color: "var(--steel)" }}>Diterima Oleh</div><div>{wo.received_by || "—"}</div></div>
          {/* Made's own explicit reason, 31 Jul: a specific mechanic
              must be identifiable on every job so he can go back and
              question that person directly if the same car has an
              issue again. */}
          <div><div style={{ fontSize: 11.5, color: "var(--steel)" }}>Mekanik</div><div>{wo.assigned_to_name || "—"}</div></div>
          <div><div style={{ fontSize: 11.5, color: "var(--steel)" }}>Catatan</div><div>{wo.notes || "—"}</div></div>
        </div>
      </div>
    );
  }

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <div style={{ fontSize: 11.5, color: "var(--steel)", textTransform: "uppercase", marginBottom: 10 }}>Detail Intake</div>
      {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
      <div className="wod-grid-2" style={{ marginBottom: 12 }}>
        <div>
          <label className="label">KM Saat Masuk</label>
          <input className="input" type="number" inputMode="numeric" min={0} value={form.odometer_km_intake} onChange={(e) => setForm({ ...form, odometer_km_intake: e.target.value })} />
        </div>
        <div>
          <label className="label">Diterima Oleh</label>
          <input className="input" value={form.received_by} onChange={(e) => setForm({ ...form, received_by: e.target.value })} placeholder="Nama staf" />
        </div>
      </div>
      <div style={{ marginBottom: 12 }}>
        <label className="label">Mekanik Penanggung Jawab</label>
        <select
          className="input" value={form.assigned_to}
          onChange={(e) => setForm({ ...form, assigned_to: e.target.value })}
          style={hasUnsavedMechanicChange ? { borderColor: "var(--rust)" } : undefined}
        >
          <option value="">— Belum ditentukan —</option>
          {mechanics.map((m) => (
            <option key={m.id} value={m.id} disabled={!m.is_active && m.id !== wo.assigned_to}>
              {m.name}{!m.is_active ? " (nonaktif)" : ""}
            </option>
          ))}
        </select>
        {/* The actual fix, 5 Aug: without this, a picked-but-unsaved
            mechanic and a genuinely saved one look identical in the
            dropdown — the only real difference is whether
            "Selesaikan Work Order" is enabled later, which is a
            confusing way to discover a forgotten click. */}
        {hasUnsavedMechanicChange && (
          <p style={{ fontSize: 11.5, color: "var(--rust)", marginTop: 4 }}>
            Klik &quot;Simpan&quot; agar mekanik ini tersimpan — belum bisa menyelesaikan work order sebelum disimpan.
          </p>
        )}
      </div>
      <div style={{ marginBottom: 14 }}>
        <label className="label">Catatan</label>
        <input className="input" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
      </div>
      <button
        className={hasAnyUnsavedChange ? "btn-rust" : "btn-ghost"}
        style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={handleSave} disabled={saving}
      >
        {saving ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : hasAnyUnsavedChange ? "Simpan Perubahan" : "Simpan"}
      </button>
    </div>
  );
}

// Chris's own explicit ask, 2 Aug — caught live from a real
// screenshot: a job line typed with a typo ("Pemasangan Kembal") had
// no way to ever be fixed, and no way to remove a wrongly-added item
// either. Shared between StageCard's per-stage list and
// JobLinesSection's unstaged list, rather than duplicating the same
// inline-edit state machine in two places — the two render locations
// only ever differed in sizing (compact vs. not), never in behavior.
function JobLineRow({ line, editable, canToggle, onToggle, onUpdated, compact }: {
  line: WorkOrderJobLine;
  editable: boolean;
  // Chris's own catch, 2 Aug — caught live in production: the
  // checkbox itself had no gate requiring the WorkOrder to have
  // actually started. A fresh OPEN WorkOrder could still have its
  // job lines ticked "done" before "Mulai WO Sekarang" was ever
  // clicked — the checkbox equivalent of the Selesaikan Work Order
  // bug fixed earlier. Deliberately a SEPARATE gate from `editable`:
  // fixing a typo or removing a wrongly-added line should still be
  // possible while OPEN (that's the whole point of the edit/delete
  // feature), but marking something "done" implies real work
  // happened, which can't be true yet.
  canToggle: boolean;
  onToggle: (id: string) => void;
  onUpdated: () => void;
  compact?: boolean;
}) {
  const [isEditing, setIsEditing] = useState(false);
  const [value, setValue] = useState(line.description);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Two conditions combined deliberately, not just one: `editable`
  // is the WO-level open-status check the caller already computes;
  // `!line.is_locked` is the backend's own, stricter rule (also
  // covers a completed stage locking its own lines even while the
  // WorkOrder overall still has other open stages). Checking both
  // client-side is real defense-in-depth, not redundancy — the
  // backend is still the actual enforcement either way (409 on a
  // stale client).
  const canModify = editable && !line.is_locked;
  const canCheck = canToggle && !line.is_locked;

  const startEdit = () => { setValue(line.description); setError(null); setIsEditing(true); };
  const cancelEdit = () => { setValue(line.description); setError(null); setIsEditing(false); };

  const save = async () => {
    const trimmed = value.trim();
    if (!trimmed) { setError("Deskripsi tidak boleh kosong."); return; }
    if (trimmed === line.description) { setIsEditing(false); return; }
    setSaving(true); setError(null);
    try {
      await workOrderJobLinesApi.update(line.id, trimmed);
      setIsEditing(false);
      onUpdated();
    } catch {
      setError("Gagal menyimpan perubahan.");
    } finally {
      setSaving(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(`Hapus item "${line.description}"?`)) return;
    setError(null);
    try {
      await workOrderJobLinesApi.remove(line.id);
      onUpdated();
    } catch {
      setError("Gagal menghapus item.");
    }
  };

  const boxSize = compact ? 16 : 20;
  const boxRadius = compact ? 4 : 5;
  const iconSize = compact ? 10 : 13;
  const fontSize = compact ? 13 : 14;

  if (isEditing) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <input
            className="input" autoFocus
            style={{ flex: 1, fontSize, padding: compact ? "4px 8px" : "6px 10px" }}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") cancelEdit(); }}
          />
          <button className="btn-ghost" style={{ fontSize: 11, padding: "4px 9px", flexShrink: 0 }} onClick={save} disabled={saving}>
            {saving ? <Loader2 size={12} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
          </button>
          <button className="btn-ghost" style={{ fontSize: 11, padding: "4px 9px", flexShrink: 0 }} onClick={cancelEdit}>
            Batal
          </button>
        </div>
        {error && <span style={{ fontSize: 11, color: "var(--danger)" }}>{error}</span>}
      </div>
    );
  }

  // Made's own confirmed handwritten note, 4 Aug: "Pekerjaan
  // bertahap: jam mulai – jam selesai" — real per-step start/end
  // timing now, not just a done/not-done flag. The checkbox is a
  // genuine 3-state cycle: Menunggu -> Sedang Berjalan -> Selesai ->
  // back to Menunggu (see WorkOrderJobLine.reset() on the backend for
  // why the cycle loops instead of dead-ending at Selesai — a real
  // mistake-correction path, not just a display nuance).
  const isInProgress = !!line.started_at && !line.completed_at;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>
      <div style={{ display: "flex", alignItems: "center", gap: compact ? 8 : 10 }}>
        <button
          className="jl-check"
          onClick={() => canCheck && onToggle(line.id)}
          disabled={!canCheck}
          title={
            !canToggle && editable ? "Tersedia setelah WO mulai dikerjakan"
            : line.is_done ? "Selesai — klik untuk mengatur ulang"
            : isInProgress ? "Sedang berjalan — klik untuk tandai selesai"
            : "Menunggu — klik untuk mulai"
          }
          style={{
            width: boxSize, height: boxSize, borderRadius: boxRadius, border: "1px solid var(--line)",
            // Chris's own explicit ask, 2 Aug: rust reads as a
            // warning/in-progress color elsewhere in this app (see
            // STATUS_COLOR's own IN_PROGRESS above) — "done" should
            // read as done, so rust is deliberately reused here for
            // the genuinely in-progress middle state instead,
            // matching that same color language rather than
            // contradicting it. #2e7d4f (green) stays reserved for
            // Selesai, same as everywhere else in this app.
            background: line.is_done ? "#2e7d4f" : isInProgress ? "var(--rust)" : "transparent",
            display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0,
            cursor: canCheck ? "pointer" : "default",
          }}
        >
          {line.is_done && <Check size={iconSize} color="#fff" />}
        </button>
        <span style={{ flex: 1, fontSize, textDecoration: line.is_done ? "line-through" : "none", color: line.is_done ? "var(--steel)" : isInProgress ? "var(--rust)" : undefined }}>
          {line.description}
        </span>
        {/* The actual missing piece, caught live in production, 5
            Aug: the checkbox/label already showed the right STATE
            (Menunggu/Sedang Berjalan/Selesai), but no TIME ever
            displayed anywhere on this page for an individual job
            line — only the parent stage's own time showed. Made's
            own note was explicitly "jam mulai – jam selesai," and
            this page never actually showed either one per item. */}
        {(line.completed_at || line.started_at) && (
          <span className="mono" style={{ fontSize: compact ? 10.5 : 11, color: "var(--steel)", flexShrink: 0 }}>
            {formatTimeOnly(line.completed_at ?? line.started_at!)}
          </span>
        )}
        {isInProgress && (
          <span style={{ fontSize: 10, fontWeight: 600, color: "var(--rust)", flexShrink: 0, whiteSpace: "nowrap" }}>
            Sedang berjalan
          </span>
        )}
        {canModify && (
          <div style={{ display: "flex", gap: 2, flexShrink: 0 }}>
            <button className="jl-icon" onClick={startEdit} title="Ubah" aria-label="Ubah item" style={{ background: "none", border: "none", cursor: "pointer", padding: 4, color: "var(--steel)", display: "flex" }}>
              <Pencil size={compact ? 12 : 13} />
            </button>
            <button className="jl-icon" onClick={remove} title="Hapus" aria-label="Hapus item" style={{ background: "none", border: "none", cursor: "pointer", padding: 4, color: "var(--steel)", display: "flex" }}>
              <Trash2 size={compact ? 12 : 13} />
            </button>
          </div>
        )}
      </div>
      {error && <span style={{ fontSize: 11, color: "var(--danger)" }}>{error}</span>}
    </div>
  );
}

// Chris's own confirmed Fase 2 v1 scope, 2 Aug: a single, revocable,
// unguessable link Made copies into WhatsApp by hand — deliberately
// manual, matching the same "no automated sending" discipline already
// established for Estimasi/Invoice PDF downloads (B3, automated
// WhatsApp, is still on hold). window.location.origin is the real
// frontend origin, not the backend API's own base URL — the public
// link points at THIS app's /track page, which then calls the API
// itself.
function TrackingLinksSection({ workOrderId }: { workOrderId: string }) {
  const [links, setLinks] = useState<TrackingLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => trackingLinksApi.list(workOrderId).then(setLinks).finally(() => setLoading(false));
  useEffect(() => { load(); }, [workOrderId]);

  const activeLinks = links.filter((l) => !l.is_revoked);

  const publicUrl = (token: string) =>
    typeof window !== "undefined" ? `${window.location.origin}/track?token=${token}` : "";

  const handleCreate = async () => {
    setCreating(true); setError(null);
    try {
      await trackingLinksApi.create(workOrderId);
      load();
    } catch {
      setError("Gagal membuat link pelacakan.");
    } finally {
      setCreating(false);
    }
  };

  const handleCopy = async (link: TrackingLink) => {
    try {
      await navigator.clipboard.writeText(publicUrl(link.token));
      setCopiedId(link.id);
      setTimeout(() => setCopiedId((id) => (id === link.id ? null : id)), 2000);
    } catch {
      setError("Gagal menyalin link — salin manual dari daftar di bawah.");
    }
  };

  const handleRevoke = async (link: TrackingLink) => {
    if (!window.confirm("Cabut link ini? Link tidak akan bisa diakses lagi setelah dicabut.")) return;
    setError(null);
    try {
      await trackingLinksApi.revoke(link.id);
      load();
    } catch {
      setError("Gagal mencabut link.");
    }
  };

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: activeLinks.length > 0 ? 12 : 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 700 }}>
          <Link2 size={15} /> Link Pelacakan untuk Pelanggan
        </div>
        <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={handleCreate} disabled={creating}>
          {creating ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : <><Plus size={13} /> Buat Link Baru</>}
        </button>
      </div>

      {loading ? (
        <p style={{ fontSize: 12.5, color: "var(--steel)" }}>Memuat…</p>
      ) : activeLinks.length === 0 ? (
        <p style={{ fontSize: 12.5, color: "var(--steel)" }}>
          Belum ada link — buat satu untuk dibagikan ke pelanggan lewat WhatsApp.
        </p>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {activeLinks.map((link) => (
            <div key={link.id} style={{ display: "flex", alignItems: "center", gap: 8, padding: "8px 10px", background: "var(--paper-3)", borderRadius: 6 }}>
              <span className="mono" style={{ flex: 1, fontSize: 12.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {publicUrl(link.token)}
              </span>
              <span style={{ fontSize: 11, color: "var(--steel)", flexShrink: 0 }}>
                {link.view_count === 0 ? "Belum dilihat" : `Dilihat ${link.view_count}×`}
              </span>
              <button
                className="jl-icon"
                onClick={() => handleCopy(link)}
                title="Salin link" aria-label="Salin link"
                style={{ background: "none", border: "none", cursor: "pointer", padding: 4, color: copiedId === link.id ? "#2e7d4f" : "var(--steel)", display: "flex", flexShrink: 0 }}
              >
                <Copy size={14} />
              </button>
              <button
                className="jl-icon"
                onClick={() => handleRevoke(link)}
                title="Cabut link" aria-label="Cabut link"
                style={{ background: "none", border: "none", cursor: "pointer", padding: 4, color: "var(--steel)", display: "flex", flexShrink: 0 }}
              >
                <XCircle size={14} />
              </button>
            </div>
          ))}
        </div>
      )}

      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "8px 10px", borderRadius: 5, fontSize: 12, marginTop: 10 }}>
          {error}
        </div>
      )}
    </div>
  );
}

function StageCard({ stage, index, total, mechanics, editable, canToggle, onUpdated }: {
  stage: WorkOrderStage; index: number; total: number; mechanics: Mechanic[]; editable: boolean; canToggle: boolean; onUpdated: () => void;
}) {
  const [desc, setDesc] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const extractMessage = (err: unknown, fallback: string) =>
    (err as { response?: { data?: { message?: string } } })?.response?.data?.message ?? fallback;

  const start = async () => {
    setError(null);
    try {
      await workOrderStagesApi.start(stage.id);
      onUpdated();
    } catch (err) {
      setError(extractMessage(err, "Gagal memulai tahap."));
    }
  };

  const complete = async () => {
    setError(null);
    try {
      await workOrderStagesApi.complete(stage.id);
      onUpdated();
    } catch (err) {
      setError(extractMessage(err, "Gagal menyelesaikan tahap."));
    }
  };

  const toggle = async (lineId: string) => {
    try {
      await workOrderJobLinesApi.toggle(lineId);
      onUpdated();
    } catch (err) {
      setError(extractMessage(err, "Gagal mengubah status item."));
    }
  };

  const addLine = async () => {
    if (!desc.trim()) return;
    setSaving(true); setError(null);
    try {
      await workOrderJobLinesApi.create(stage.work_order, desc.trim(), stage.id);
      setDesc("");
      onUpdated();
    } catch (err) {
      setError(extractMessage(err, "Gagal menambah item."));
    } finally {
      setSaving(false);
    }
  };

  // Made's own diagram showed real, named mechanics working stages
  // in parallel — this is the concrete UI for that. Deliberately
  // optional: nothing about starting/completing a stage requires an
  // assignment, same "trust human judgment" reasoning as completing
  // a stage never requiring all its job lines checked off first.
  const assignMechanic = async (mechanicId: string) => {
    setError(null);
    try {
      await workOrderStagesApi.update(stage.id, { assigned_to: mechanicId || null });
      onUpdated();
    } catch (err) {
      setError(extractMessage(err, "Gagal menetapkan mekanik."));
    }
  };

  // Chris's own ask, 3 Aug — "Option A": match the visual language
  // of Sansan's original mockup (numbered circles, connecting line,
  // soft status pills) WITHOUT following it into fabricating
  // per-job-line timestamps. Made's own call on whether job lines
  // should ever become real, independently-tracked stages (Sansan's
  // mockup's actual granularity) is still pending — this only
  // restyles what's already real: one circle per genuine
  // WorkOrderStage, using its own real started_at/completed_at.
  const isDone = !!stage.completed_at;
  const isInProgress = !!stage.started_at && !isDone;
  const circleColor = isDone ? "#2e7d4f" : isInProgress ? "var(--rust)" : "var(--steel-lt)";
  const circleBg = isDone || isInProgress ? circleColor : "transparent";
  const circleTextColor = isDone || isInProgress ? "#fff" : "var(--steel)";

  return (
    <div style={{ display: "flex", gap: 14, marginBottom: 10 }}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", flexShrink: 0, width: 28 }}>
        <div style={{
          width: 28, height: 28, borderRadius: "50%", flexShrink: 0,
          background: circleBg, border: `2px solid ${circleColor}`,
          display: "flex", alignItems: "center", justifyContent: "center",
          color: circleTextColor, fontSize: 13, fontWeight: 700,
        }}>
          {isDone ? <Check size={14} /> : index + 1}
        </div>
        {/* Connecting line to the next stage — omitted after the
            last one. Relies on this gutter column stretching to the
            card's own real rendered height (flexbox default
            align-items: stretch on the row above), not a fixed pixel
            guess — a card with more job lines genuinely grows taller,
            and the line grows with it. */}
        {index < total - 1 && (
          <div style={{ width: 2, flex: 1, background: isDone ? "#2e7d4f" : "var(--line)", marginTop: 4, minHeight: 20 }} />
        )}
      </div>

      <div className="card" style={{ flex: 1, marginBottom: 0 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6, gap: 8 }}>
          <span style={{ fontWeight: 600, fontSize: 14, display: "flex", alignItems: "center", gap: 6 }}>
            {stage.name}
            {/* Made's own literal example: an oil change + brake pads
                taking more than 2 hours. Only ever shown while a stage
                is genuinely in-progress and past its own threshold —
                is_overdue already accounts for a completed stage never
                qualifying, regardless of how long it actually took. */}
            {stage.is_overdue && (
              <span style={{ display: "inline-flex", alignItems: "center", gap: 3, fontSize: 10.5, fontWeight: 600, color: "var(--danger)", background: "var(--danger-light)", padding: "2px 7px", borderRadius: 20 }}>
                <AlertTriangle size={10} /> Lama
              </span>
            )}
          </span>
          {isDone ? (
            <span style={{ fontSize: 11, fontWeight: 600, color: "#2e7d4f", background: "#e3f3e9", padding: "3px 10px", borderRadius: 20, display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }}>
              <Check size={11} /> Selesai
            </span>
          ) : editable ? (
            !stage.started_at ? (
              <button className="btn-ghost" style={{ fontSize: 11.5, padding: "4px 10px", flexShrink: 0 }} onClick={start}>Mulai Tahap</button>
            ) : (
              // Chris's own catch, 4 Aug — caught live in production:
              // this gate never existed at the stage level, only for
              // the whole WorkOrder (see allJobLinesDone further
              // below for that same rule). A stage could be marked
              // Selesai while its own job lines underneath were still
              // Sedang Berjalan or Menunggu — a real, visible
              // contradiction once job lines got real 3-state timing
              // (Option B, same day). Real enforcement lives on the
              // backend (WorkOrderStageCompleteView's own 409); this
              // is the proactive layer.
              (() => {
                const stageJobLinesDone = stage.job_lines.length > 0 && stage.job_lines.every((line) => line.is_done);
                return (
                  <button
                    className="btn-ghost" style={{ fontSize: 11.5, padding: "4px 10px", flexShrink: 0 }}
                    onClick={complete} disabled={!stageJobLinesDone}
                    title={!stageJobLinesDone ? "Selesaikan semua item pekerjaan di tahap ini dulu" : undefined}
                  >
                    Selesaikan Tahap
                  </button>
                );
              })()
            )
          ) : (
            // Chris's own catch, 3 Aug: this case previously rendered
            // nothing at all — a real, small gap. Read-only view of a
            // still-open stage (e.g. viewing a closed WO's own
            // history) now shows a proper status pill instead of a
            // blank space, matching the mockup's own "Sedang
            // Berjalan"/"Menunggu" treatment.
            <span style={{ fontSize: 11, fontWeight: 600, color: isInProgress ? "var(--rust)" : "var(--steel)", background: isInProgress ? "#fbeae2" : "var(--paper-3)", padding: "3px 10px", borderRadius: 20, flexShrink: 0 }}>
              {isInProgress ? "Sedang Berjalan" : "Menunggu"}
            </span>
          )}
        </div>

      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "7px 10px", borderRadius: 5, fontSize: 12, marginBottom: 10, display: "flex", alignItems: "center", gap: 6 }}>
          <AlertTriangle size={12} /> {error}
        </div>
      )}

      <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 8 }}>
        <span style={{ fontSize: 11.5, color: "var(--steel)" }}>Dikerjakan oleh:</span>
        {editable ? (
          <select
            value={stage.assigned_to ?? ""}
            onChange={(e) => assignMechanic(e.target.value)}
            className="input"
            style={{ fontSize: 12, padding: "3px 8px", width: "auto" }}
          >
            <option value="">— Belum ditentukan —</option>
            {mechanics.map((m) => (
              <option key={m.id} value={m.id} disabled={!m.is_active && m.id !== stage.assigned_to}>
                {m.name}{!m.is_active ? " (nonaktif)" : ""}
              </option>
            ))}
          </select>
        ) : (
          <span style={{ fontSize: 12.5, fontWeight: 500 }}>{stage.assigned_to_name ?? "—"}</span>
        )}
      </div>

      {(stage.started_at || stage.completed_at) && (
        <div className="mono" style={{ fontSize: 11, color: "var(--steel)", marginBottom: 10 }}>
          {stage.started_at && <>Mulai: {formatCompactDateTime(stage.started_at)}</>}
          {stage.completed_at && <> · Selesai: {formatCompactDateTime(stage.completed_at)}</>}
        </div>
      )}

      <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: editable ? 10 : 0 }}>
        {stage.job_lines.length === 0 && <p style={{ fontSize: 12.5, color: "var(--steel)" }}>Belum ada item di tahap ini.</p>}
        {stage.job_lines.map((line) => (
          <JobLineRow key={line.id} line={line} editable={editable} canToggle={canToggle} onToggle={toggle} onUpdated={onUpdated} compact />
        ))}
      </div>

      {editable && (
        <div style={{ display: "flex", gap: 6 }}>
          <input
            className="input" style={{ flex: 1, fontSize: 13, padding: "6px 10px" }}
            placeholder="Tambah item ke tahap ini" value={desc}
            onChange={(e) => setDesc(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addLine()}
          />
          <button className="btn-ghost" style={{ fontSize: 11.5, padding: "6px 10px" }} onClick={addLine} disabled={saving}>
            {saving ? <Loader2 size={12} style={{ animation: "spin 1s linear infinite" }} /> : <Plus size={12} />}
          </button>
        </div>
      )}
      </div>
    </div>
  );
}

function StagesSection({ wo, mechanics, onUpdated }: { wo: WorkOrder; mechanics: Mechanic[]; onUpdated: () => void }) {
  const editable = OPEN_STATUSES.includes(wo.status);
  // Chris's own catch, 2 Aug: a job line's checkbox must not be
  // usable until the WorkOrder has actually left OPEN — same real
  // rule as the "Selesaikan Work Order" fix, one level down. Editing
  // text (canModify inside JobLineRow) stays available while OPEN;
  // only marking something "done" requires real work to have begun.
  const canToggle = wo.status !== "OPEN";
  const [showAdd, setShowAdd] = useState(false);
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Purely additive — a routine, single-visit repair never creates a
  // stage at all, and this section renders nothing but a small,
  // easy-to-ignore "+ Tambah Tahap" affordance in that case. Made's
  // own scoping: stages are for genuinely multi-phase jobs (heavy
  // collision/overhaul work), not something every job is expected to use.
  if (wo.stages.length === 0 && !editable) return null;

  const addStage = async () => {
    if (!name.trim()) return;
    setSaving(true); setError(null);
    try {
      await workOrderStagesApi.create(wo.id, name.trim());
      setName("");
      setShowAdd(false);
      onUpdated();
    } catch (err) {
      const message = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setError(message ?? "Gagal menambah tahap.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div style={{ marginBottom: 20 }}>
      {wo.stages.length > 0 && (
        <>
          <h3 style={{ fontSize: 15, fontWeight: 700, marginBottom: 10 }}>Tahap Pengerjaan</h3>
          {wo.stages.map((stage, index) => (
            <StageCard key={stage.id} stage={stage} index={index} total={wo.stages.length} mechanics={mechanics} editable={editable} canToggle={canToggle} onUpdated={onUpdated} />
          ))}
        </>
      )}
      {error && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginTop: wo.stages.length > 0 ? 8 : 0, marginBottom: 4 }}>
          {error}
        </div>
      )}
      {editable && (
        showAdd ? (
          <div style={{ display: "flex", gap: 8, marginTop: wo.stages.length > 0 || error ? 8 : 0 }}>
            <input
              className="input" style={{ flex: 1 }} placeholder="Nama tahap, cth. Body Repair"
              value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addStage()}
            />
            <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={addStage} disabled={saving}>
              {saving ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : "Tambah"}
            </button>
            <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={() => { setShowAdd(false); setError(null); }}>Batal</button>
          </div>
        ) : (
          <button
            className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px", marginTop: wo.stages.length > 0 ? 8 : 0 }}
            onClick={() => setShowAdd(true)}
          >
            <Plus size={13} /> Tambah Tahap{wo.stages.length === 0 && " (untuk pekerjaan besar/bertahap)"}
          </button>
        )
      )}
    </div>
  );
}

function JobLinesSection({ wo, serviceItems, onUpdated }: { wo: WorkOrder; serviceItems: ServiceItem[]; onUpdated: () => void }) {
  const editable = OPEN_STATUSES.includes(wo.status);
  // Chris's own catch, 2 Aug — caught live from a real screenshot
  // (WO #22, "Bongkar kaburator" struck through while still OPEN,
  // "Mulai WO Sekarang" never clicked): the checkbox needs its own
  // gate, separate from `editable`. Text edit/delete stay available
  // while OPEN (fixing a typo before work starts is still valid);
  // marking something "done" implies real work happened, which
  // can't be true yet.
  const canToggle = wo.status !== "OPEN";
  const [desc, setDesc] = useState("");
  const [saving, setSaving] = useState(false);
  // 21 Oct 2026 (Phase 21, Task 21.4) — the Daftar Jasa item picked, if any.
  // No price is ever shown here (Made, 12 Sep: no prices on the WO).
  const [serviceItemId, setServiceItemId] = useState<string | null>(null);
  const [serviceItemName, setServiceItemName] = useState("");

  // Only the unstaged lines — anything grouped into a stage already
  // renders inside its own StageCard above, and showing it twice
  // here would be pure duplication, not a second, different view.
  const unstagedLines = wo.job_lines.filter((line) => !line.stage);

  const addLine = async () => {
    if (!desc.trim()) return;
    setSaving(true);
    try {
      await workOrderJobLinesApi.create(wo.id, desc.trim(), undefined, serviceItemId ?? undefined);
      setDesc(""); setServiceItemId(null); setServiceItemName("");
      onUpdated();
    } finally {
      setSaving(false);
    }
  };

  const toggle = async (lineId: string) => {
    await workOrderJobLinesApi.toggle(lineId);
    onUpdated();
  };

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <h3 style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>
        {wo.stages.length > 0 ? "Pekerjaan Lain (Tanpa Tahap)" : "Pekerjaan"}
      </h3>
      {unstagedLines.length === 0 && <p style={{ color: "var(--steel)", fontSize: 13.5, marginBottom: 12 }}>Belum ada item pekerjaan.</p>}
      <div style={{ display: "flex", flexDirection: "column", gap: 8, marginBottom: editable ? 14 : 0 }}>
        {unstagedLines.map((line) => (
          <JobLineRow key={line.id} line={line} editable={editable} canToggle={canToggle} onToggle={toggle} onUpdated={onUpdated} />
        ))}
      </div>
      {editable && (
        <div className="wod-add-row">
          <JasaSearchInput
            style={{ flex: 1 }} placeholder="Deskripsi pekerjaan — ketik untuk cari di Daftar Jasa"
            value={desc} items={serviceItems} showPrices={false}
            onChange={(text) => {
              setDesc(text);
              if (serviceItemId && text !== serviceItemName) { setServiceItemId(null); setServiceItemName(""); }
            }}
            onPick={(item) => { setDesc(item.name); setServiceItemId(item.id); setServiceItemName(item.name); }}
            onEnter={addLine}
          />
          <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={addLine} disabled={saving}>
            <Plus size={13} /> Tambah
          </button>
        </div>
      )}
    </div>
  );
}

function MaterialLinesSection({ wo, catalog, onUpdated }: { wo: WorkOrder; catalog: Part[]; onUpdated: () => void }) {
  const editable = OPEN_STATUSES.includes(wo.status);
  const [partId, setPartId] = useState("");
  const [qty, setQty]       = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError]   = useState<string | null>(null);
  // 20 Sep 2026 — the readiness gate's own 409 on part consumption, with its real reasons.
  const [blocked, setBlocked] = useState<ReadinessBlockedError | null>(null);

  const addLine = async () => {
    if (!partId || !qty) return;
    setSaving(true); setError(null); setBlocked(null);
    try {
      await workOrderMaterialLinesApi.create(wo.id, { part: partId, quantity: Number(qty) });
      setPartId(""); setQty("");
      onUpdated();
    } catch (err) {
      // 20 Sep 2026 — adding a material line is a readiness-gated action (it is the real
      // moment stock deducts and a PartConsumed event posts). This used to answer EVERY
      // failure with "check stock availability", which sent people hunting for a stock
      // problem that did not exist. A gate 409 now gets the shared notice; any other
      // failure shows the server's own message when it sent one, keeping the old text
      // only as the fallback.
      const gate = readinessBlockFromError(err, "Material belum dapat ditambahkan.");
      if (gate) {
        setBlocked(gate);
      } else {
        const apiMessage = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
        setError(apiMessage || "Gagal menambahkan material — periksa ketersediaan stok.");
      }
    } finally {
      setSaving(false);
    }
  };

  const removeLine = async (lineId: string) => {
    // Simple, honest prompt rather than silently defaulting — Made
    // specifically described customer-cancelled parts (already
    // installed, then removed mid-repair on a multi-day job) as a
    // real, recurring scenario distinct from a plain mistake.
    const customerCancelled = window.confirm(
      "Apakah pelanggan yang membatalkan part ini?\n\nOK = Ya, pelanggan membatalkan\nBatal = Tidak, ini koreksi kesalahan input"
    );
    await workOrderMaterialLinesApi.remove(lineId, customerCancelled ? "customer_cancelled_part" : "correction");
    onUpdated();
  };

  return (
    <div className="card" style={{ marginBottom: 20 }}>
      <h3 style={{ fontSize: 15, fontWeight: 700, marginBottom: 14 }}>Material</h3>
      {blocked && <ReadinessBlockNotice blocked={blocked} />}
      {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 14 }}>{error}</div>}
      {wo.material_lines.length === 0 && <p style={{ color: "var(--steel)", fontSize: 13.5, marginBottom: 12 }}>Belum ada material digunakan.</p>}
      <div style={{ display: "flex", flexDirection: "column", gap: 6, marginBottom: editable ? 14 : 0 }}>
        {wo.material_lines.map((line) => (
          <div key={line.id} className="mono" style={{ fontSize: 13, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span>{line.part_name} × {line.quantity} {line.unit}</span>
            {/* 16 Oct 2026 (Phase 21, Task 21.1) -- no price on a Work Order
                (Made, 12 Sep note). The Rp column showed the part's COST. */}
            <span style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {editable && (
                <button className="jl-icon" onClick={() => removeLine(line.id)} aria-label={`Hapus ${line.part_name}`} style={{ background: "none", border: "none", display: "flex", color: "var(--steel)", cursor: "pointer" }}>
                  <Trash2 size={14} />
                </button>
              )}
            </span>
          </div>
        ))}
      </div>
      {editable && (
        <div className="wod-add-row">
          <select className="input wod-add-main" value={partId} onChange={(e) => setPartId(e.target.value)}>
            <option value="">— Pilih Part —</option>
            {catalog.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.current_stock} {p.unit})</option>)}
          </select>
          <input className="input" style={{ width: 90 }} type="number" inputMode="decimal" min={0} step="0.01" placeholder="Jml" value={qty} onChange={(e) => setQty(e.target.value)} />
          <button className="btn-ghost" style={{ fontSize: 12.5, padding: "6px 12px" }} onClick={addLine} disabled={saving}>
            <Plus size={13} /> Tambah
          </button>
        </div>
      )}
    </div>
  );
}

function WorkOrderDetailContent() {
  const searchParams = useSearchParams();
  const workOrderId = searchParams.get("id") ?? "";
  const [wo, setWo] = useState<WorkOrder | null>(null);
  const [catalog, setCatalog] = useState<Part[]>([]);
  const [mechanics, setMechanics] = useState<Mechanic[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 20 Sep 2026 — was new Date().toISOString().slice(0, 10): the UTC day, which reads
  // YESTERDAY between 00:00 and 07:00 WIB — and this date is what the job's cost posts
  // under (on the 1st of a month, the previous, possibly closed, period).
  const [closeDate, setCloseDate] = useState(() => todayISO());
  const [downloadingPdf, setDownloadingPdf] = useState(false);
  // 15 Dec 2026 — "WO di HP": Selesaikan and Batalkan each ask once more in a
  // sheet (components/ui/Sheet), on every screen. Batalkan used to act on
  // the first click — on a phone that is one stray thumb from cancelling a
  // job and returning its parts to stock. The readiness gate's reasons for
  // a refused close now show inside the sheet, next to the button.
  const [sheet, setSheet] = useState<null | "close" | "cancel">(null);
  const [sheetError, setSheetError] = useState<SheetErrorValue | null>(null);
  const { refresh: refreshActionItems } = useActionItems();

  const load = () => workOrdersApi.get(workOrderId).then(setWo).finally(() => setLoading(false));
  useEffect(() => { if (workOrderId) load(); }, [workOrderId]);
  useEffect(() => { partsApi.list().then(setCatalog); }, []);
  // 21 Oct 2026 (Phase 21, Task 21.4) — names only are shown on the WO.
  const [serviceItems, setServiceItems] = useState<ServiceItem[]>([]);
  useEffect(() => { serviceItemsApi.list().then((res) => setServiceItems(res.results)).catch(() => setServiceItems([])); }, []);
  // Fetched once at this level, not per-StageCard — every stage on
  // this WO shares the same roster, so this avoids N duplicate calls
  // for N stage cards. Includes inactive mechanics deliberately: an
  // already-assigned stage referencing a since-deactivated mechanic
  // must still show their real name, not silently disappear from
  // the picker's own source data.
  useEffect(() => { mechanicsApi.list().then(setMechanics); }, []);

  const advanceStatus = async (status: "IN_PROGRESS" | "QC") => {
    setBusy(true); setError(null);
    try {
      await workOrdersApi.updateStatus(workOrderId, status);
      load();
      void refreshActionItems(true);   // QC adds a "siap ditutup" item
    } catch (err) {
      const apiMessage = (err as { response?: { data?: { message?: string } } })?.response?.data?.message;
      setError(apiMessage || "Gagal mengubah status.");
    } finally {
      setBusy(false);
    }
  };

  const openSheet = (which: "close" | "cancel") => {
    setSheetError(null);
    if (which === "close") setCloseDate(todayISO());
    setSheet(which);
  };

  // 20 Sep 2026 — closing is a readiness-gated action; 15 Dec 2026 — its
  // reasons show inside the sheet, right where the person tapped.
  const handleClose = async () => {
    if (busy) return;   // a double tap must not send twice
    setBusy(true); setSheetError(null);
    try {
      await workOrdersApi.close(workOrderId, closeDate);
      setSheet(null);
      load();
      void refreshActionItems(true);
    } catch (err) {
      setSheetError(sheetErrorFrom(err, "Work order belum dapat diselesaikan."));
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    if (busy) return;
    setBusy(true); setSheetError(null);
    try {
      await workOrdersApi.cancel(workOrderId);
      setSheet(null);
      load();
      void refreshActionItems(true);
    } catch (err) {
      setSheetError(sheetErrorFrom(err, "Gagal membatalkan work order."));
    } finally {
      setBusy(false);
    }
  };

  // 15 Dec 2026 — "Foto ke WO" lands here with #foto: once the page has
  // drawn, bring the photos into view (the browser's own jump happens
  // before the WO has loaded, when there is nothing to jump to yet).
  const loaded = !!wo;
  useEffect(() => {
    if (!loaded || typeof window === "undefined" || window.location.hash !== "#foto") return;
    const id = window.requestAnimationFrame(() => document.getElementById("foto")?.scrollIntoView({ block: "start" }));
    return () => window.cancelAnimationFrame(id);
  }, [loaded]);

  // Made's own confirmed answer, 1 Aug: an internal, no-price job
  // ticket for the mechanic, available the moment "Mulai Dikerjakan"
  // is clicked. Gated on wo.status !== "OPEN", NOT wo.work_started_at
  // — that field is deliberately Estimate-only (see WorkOrder.
  // mark_started() on the backend) and stays null forever for a
  // direct-entry WorkOrder, which is the majority of real jobs.
  // Caught this the hard way mid-build: gating on work_started_at
  // would've left this permanently disabled for most work orders.
  const handleDownloadPdf = async () => {
    if (!wo) return;
    setDownloadingPdf(true); setError(null);
    try {
      const blob = await workOrdersApi.downloadJobTicketPdf(wo.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `WO_${wo.number}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("Gagal mengunduh job ticket.");
    } finally {
      setDownloadingPdf(false);
    }
  };

  // Chris's own explicit ask, 1 Aug: unlike estimate-detail/invoice-
  // detail, this page has no dedicated print-styled layout — it's
  // all live editable forms (selects, checkboxes, delete icons). A
  // raw window.print() here would print that messy interactive UI
  // verbatim, not a clean ticket. Rather than building and
  // maintaining a second, React-only copy of the exact same layout
  // already built once in workorders/pdf.py, "Cetak" opens the same
  // PDF in a new tab instead — one real source of truth, and the
  // browser's own PDF viewer handles printing from there. Genuinely
  // simpler than Estimasi/Invoice's own two-copies-of-the-same-
  // layout pattern, not a shortcut around it.
  const handlePrint = async () => {
    if (!wo) return;
    setDownloadingPdf(true); setError(null);
    try {
      const blob = await workOrdersApi.downloadJobTicketPdf(wo.id);
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank");
    } catch {
      setError("Gagal membuka job ticket.");
    } finally {
      setDownloadingPdf(false);
    }
  };

  if (!workOrderId) {
    return <div style={{ color: "var(--danger)" }}>Work order tidak ditemukan — tidak ada ID yang diberikan.</div>;
  }
  if (loading || !wo) {
    return <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>;
  }

  // Chris's own explicit ask, 2 Aug — caught live in production:
  // "Ajukan Pemeriksaan" sat right next to "Selesaikan Work Order"
  // with no ordering signal at all, and nothing stopped submitting a
  // job for QC before the actual work was ever checked off. A
  // WorkOrder with zero job lines is also treated as "not done" —
  // there's nothing to have verified yet.
  const allJobLinesDone = wo.job_lines.length > 0 && wo.job_lines.every((line) => line.is_done);

  return (
    <div className="wod">
      <div className="wod-top">
        <Link href={`/dashboard/vehicle-detail?id=${wo.vehicle}`} style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13.5, color: "var(--steel)" }}>
          <ArrowLeft size={14} /> Kembali ke Kendaraan
        </Link>
        {/* Chris's own explicit ask, 1 Aug: a real, printable/
            downloadable job ticket for the mechanic — gated on
            wo.status !== "OPEN", not wo.work_started_at (that field
            is Estimate-only, see the backend's own mark_started()).
            Backend enforces this for real (409 if still OPEN);
            disabled-with-tooltip here just keeps SA from hitting
            that error in the common case, same pattern as the PDF
            gate on estimate-detail. */}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            className="btn-ghost"
            onClick={handleDownloadPdf}
            disabled={downloadingPdf || wo.status === "OPEN"}
            title={wo.status === "OPEN" ? "Tersedia setelah WO mulai dikerjakan" : undefined}
          >
            {downloadingPdf ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : <Download size={15} />}
            <span><span className="wod-hide-narrow">Download </span>PDF</span>
          </button>
          <button
            className="btn-rust"
            onClick={handlePrint}
            disabled={downloadingPdf || wo.status === "OPEN"}
            title={wo.status === "OPEN" ? "Tersedia setelah WO mulai dikerjakan" : undefined}
          >
            <Printer size={15} /> Cetak
          </button>
        </div>
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 8 }}>
        <div>
          <span className="mono" style={{ fontSize: 22, fontWeight: 700, background: "var(--ink)", color: "var(--paper)", padding: "5px 12px", borderRadius: 5, display: "inline-block" }}>
            WO #{wo.number}
          </span>
        </div>
        <span style={{ fontSize: 11.5, fontWeight: 600, padding: "4px 12px", borderRadius: 20, color: "#fff", background: STATUS_COLOR[wo.status] }}>
          {STATUS_LABEL[wo.status]}
        </span>
      </div>

      <p style={{ color: "var(--steel)", fontSize: 14, marginBottom: wo.work_started_at ? 6 : 20 }}>
        {wo.vehicle_plate} · {wo.customer_name}
      </p>

      {wo.work_started_at && (
        <p style={{ color: "var(--workshop)", fontSize: 13, marginBottom: wo.is_overdue ? 8 : 20, display: "flex", alignItems: "center", gap: 6 }}>
          <Check size={13} />
          Mulai dikerjakan: <span className="mono">{formatDateTimeWithClock(wo.work_started_at)}</span>
        </p>
      )}

      {/* Made's own literal example: an oil change + brake pads
          taking more than 2 hours. Whole-WorkOrder version of the
          same signal shown per-stage in StageCard below — a routine
          job has no stages at all, so it needs this at the WO level
          too, not only inside stage cards. */}
      {wo.is_overdue && (
        <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "8px 12px", borderRadius: 5, fontSize: 13, marginBottom: 20, display: "flex", alignItems: "center", gap: 6 }}>
          <AlertTriangle size={13} /> Pekerjaan ini sudah berjalan lebih lama dari perkiraan.
        </div>
      )}

      <TrackingLinksSection workOrderId={wo.id} />

      {error && <div style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 5, fontSize: 13, marginBottom: 16 }}>{error}</div>}

      <IntakeCard wo={wo} mechanics={mechanics} onUpdated={load} />
      <StagesSection wo={wo} mechanics={mechanics} onUpdated={load} />
      <JobLinesSection wo={wo} serviceItems={serviceItems} onUpdated={load} />
      <MaterialLinesSection wo={wo} catalog={catalog} onUpdated={load} />
      {/* 13 Dec 2026 — Work Order photos (QR card for mechanics' phones). */}
      <WorkOrderPhotosPanel workOrderId={wo.id} woStatus={wo.status} plate={wo.vehicle_plate} woNumber={wo.number} />

      {wo.status === "DONE" && (
        <div className="card" style={{ textAlign: "center", padding: 24 }}>
          <p style={{ fontSize: 14, marginBottom: 10 }}>Work order selesai — catatan servis telah dibuat.</p>
          <Link href={`/dashboard/vehicle-detail?id=${wo.vehicle}`} className="btn-rust" style={{ display: "inline-flex" }}>
            Lihat Riwayat Servis
          </Link>
        </div>
      )}

      {wo.status === "CANCELLED" && (
        <div className="card" style={{ textAlign: "center", padding: 24, color: "var(--steel)" }}>
          <AlertTriangle size={20} style={{ marginBottom: 8 }} />
          <p style={{ fontSize: 14 }}>Work order ini telah dibatalkan. Stok yang terpakai sudah dikembalikan.</p>
        </div>
      )}

      {/* 15 Dec 2026 — "WO di HP": the next step for this WO, in one bar.
          On phones it stays stuck to the bottom of the screen (above the
          bottom bar) so Made never scrolls past photos and job lines to
          find it; on bigger screens it sits at the end of the page as
          before. The rules are unchanged:
            - Ajukan Pemeriksaan only when every job line is done (Chris,
              2 Aug — caught live in production)
            - Selesaikan only from QC — every job goes through QC, Made
              does it himself on simple jobs (Made, 2 Aug)
            - Selesaikan needs a responsible mechanic (Made, 4 Aug: "Harus
              dicegat penerbitan WO selesai tanpa mekanik!")
          The backend enforces all three (409); this is the proactive
          layer. On a touch screen a tooltip never shows, so the reason a
          button is off is written under it. */}
      {OPEN_STATUSES.includes(wo.status) && (
        <div className="wod-actions">
          {wo.status === "IN_PROGRESS" && !allJobLinesDone && (
            <p className="wod-actions-hint">Selesaikan semua item pekerjaan dulu sebelum mengajukan pemeriksaan.</p>
          )}
          {wo.status === "QC" && !wo.assigned_to && (
            <p className="wod-actions-hint">Pilih mekanik penanggung jawab di Detail Intake, lalu Simpan.</p>
          )}
          <div className="wod-actions-row">
            <a href="#foto" className="btn-ghost wod-actions-photo" aria-label="Ke foto kendaraan">
              <Camera size={17} aria-hidden="true" />
            </a>
            <button type="button" className="btn-ghost" disabled={busy} onClick={() => openSheet("cancel")}>Batalkan</button>
            {wo.status === "OPEN" && (
              <button type="button" className="btn-rust wod-actions-main" disabled={busy} onClick={() => advanceStatus("IN_PROGRESS")}>
                {/* 15 Dec 2026 — the short label on phones (the long one
                    wrapped to two lines on Chris's iPhone 8 Plus). */}
                <span className="wod-hide-narrow">Mulai WO #{wo.number} Sekarang</span>
                <span className="wod-show-narrow">Mulai WO</span>
              </button>
            )}
            {wo.status === "IN_PROGRESS" && (
              <button
                type="button" className="btn-rust wod-actions-main"
                disabled={busy || !allJobLinesDone}
                onClick={() => advanceStatus("QC")}
                title={!allJobLinesDone ? "Selesaikan semua item pekerjaan dulu sebelum mengajukan pemeriksaan" : undefined}
              >
                Ajukan Pemeriksaan
              </button>
            )}
            {wo.status === "QC" && (
              <button
                type="button" className="btn-rust wod-actions-main" disabled={busy || !wo.assigned_to}
                onClick={() => openSheet("close")}
                title={!wo.assigned_to ? "Pilih mekanik penanggung jawab di atas, lalu klik Simpan" : undefined}
              >
                Selesaikan Work Order
              </button>
            )}
          </div>
        </div>
      )}

      {sheet === "close" && (
        <Sheet
          busy={busy} onClose={() => setSheet(null)}
          title={<>Selesaikan WO <span className="mono">#{wo.number}</span>?</>}
        >
          <dl className="sheet-facts">
            <div><dt>Kendaraan</dt><dd><span className="mono">{wo.vehicle_plate}</span></dd></div>
            <div><dt>Pelanggan</dt><dd>{wo.customer_name || "—"}</dd></div>
            <div><dt>Mekanik</dt><dd>{wo.assigned_to_name || "—"}</dd></div>
          </dl>
          <div style={{ marginBottom: 12 }}>
            <label className="label" htmlFor="wod-close-date">Tanggal Servis</label>
            {/* Defaults to today but editable — this is what lets a Work
                Order genuinely replace the old free-text quick entry:
                backdating a visit that happened days ago, not just
                logging one that just finished. */}
            <input
              id="wod-close-date" className="input" type="date" max={todayISO()}
              value={closeDate} onChange={(e) => setCloseDate(e.target.value)}
            />
          </div>
          <p className="sheet-note">WO dikunci menjadi riwayat servis kendaraan dan tidak bisa diubah lagi.</p>
          <SheetError error={sheetError} />
          <div className="sheet-actions">
            <button type="button" className="btn-rust sheet-btn" onClick={handleClose} disabled={busy || !closeDate}>
              {busy && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
              Ya, selesaikan
            </button>
          </div>
          <button type="button" className="sheet-cancel" onClick={() => setSheet(null)} disabled={busy}>Batal</button>
        </Sheet>
      )}

      {sheet === "cancel" && (
        <Sheet
          busy={busy} onClose={() => setSheet(null)}
          title={<>Batalkan WO <span className="mono">#{wo.number}</span>?</>}
        >
          <dl className="sheet-facts">
            <div><dt>Kendaraan</dt><dd><span className="mono">{wo.vehicle_plate}</span></dd></div>
            <div><dt>Pelanggan</dt><dd>{wo.customer_name || "—"}</dd></div>
          </dl>
          <p className="sheet-note">
            Work order dibatalkan dan tidak bisa dibuka lagi.
            {wo.material_lines.length > 0 && " Part yang sudah dipakai dikembalikan ke stok."}
          </p>
          <SheetError error={sheetError} />
          <div className="sheet-actions">
            <button type="button" className="btn-danger-solid sheet-btn" onClick={handleCancel} disabled={busy}>
              {busy && <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} aria-hidden="true" />}
              Ya, batalkan WO
            </button>
          </div>
          <button type="button" className="sheet-cancel" onClick={() => setSheet(null)} disabled={busy}>Tidak, kembali</button>
        </Sheet>
      )}
    </div>
  );
}

export default function WorkOrderDetailPage() {
  return (
    <Suspense fallback={
      <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}>
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…
      </div>
    }>
      <WorkOrderDetailContent />
    </Suspense>
  );
}
