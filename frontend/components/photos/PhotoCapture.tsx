"use client";
// =============================================================================
// === frontend/components/photos/PhotoCapture.tsx ===
// =============================================================================
// 13 Dec 2026 — the phone upload screen, shared by the QR card page
// (/foto) and the mechanic login (/mekanik/foto). The plate is shown big
// on purpose: the mechanic never picks a car, the Work Order decides it.
//
// Flow: pick stage -> "Ambil Foto" (camera) or gallery (several at once)
// -> each photo is shrunk on the phone (lib/imageResize.ts), then sent
// one at a time with a progress bar. A failed photo stays in the list
// with "Coba lagi". Own photos can be undone for 10 minutes.
import { prepareForUpload } from "@/lib/imageResize";
import {
  countByStage, emptyCounts, PHOTO_STAGES, PhotoStage, StageCounts, stageTone, WoPhoto,
} from "@/lib/woPhotos";
import { Camera, ImagePlus, Loader2, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

type ItemStatus = "waiting" | "resizing" | "uploading" | "done" | "error" | "removed";

interface QueueItem {
  key: string;
  file: File;
  preview: string | null;
  stage: PhotoStage;
  caption: string;
  status: ItemStatus;
  progress: number;
  error?: string;
  photo?: WoPhoto;
}

export interface PhotoCaptureProps {
  plate: string;
  vehicleModel: string;
  woNumber: string;
  initialCounts?: StageCounts;
  limit: number;
  /** QR page: the mechanic picks their name. */
  mechanics?: { id: string; name: string; assigned: boolean }[];
  rememberKey?: string;
  /** Mechanic login: name is known. */
  mechanicName?: string;
  upload: (file: File, stage: PhotoStage, caption: string, mechanicId: string | null,
           onProgress: (f: number) => void) => Promise<WoPhoto>;
  remove?: (photo: WoPhoto) => Promise<void>;
}

function readStored(key?: string): string {
  if (!key || typeof window === "undefined") return "";
  try { return window.localStorage.getItem(key) ?? ""; } catch { return ""; }
}

function writeStored(key: string | undefined, value: string) {
  if (!key || typeof window === "undefined") return;
  try { window.localStorage.setItem(key, value); } catch { /* private mode */ }
}

export default function PhotoCapture(props: PhotoCaptureProps) {
  const { plate, vehicleModel, woNumber, limit, mechanics, mechanicName, upload, remove, rememberKey } = props;
  const [stage, setStage] = useState<PhotoStage>("BEFORE");
  const [caption, setCaption] = useState("");
  const [mechanicId, setMechanicId] = useState<string>("");
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [baseCounts] = useState<StageCounts>(props.initialCounts ?? emptyCounts());
  const [notice, setNotice] = useState<string | null>(null);
  const running = useRef(false);
  const queueRef = useRef<QueueItem[]>([]);
  const cameraRef = useRef<HTMLInputElement>(null);
  const galleryRef = useRef<HTMLInputElement>(null);

  queueRef.current = queue;

  // Pick the remembered name (QR page), or the only assigned mechanic.
  useEffect(() => {
    if (!mechanics) return;
    const stored = readStored(rememberKey);
    if (stored && mechanics.some((m) => m.id === stored)) { setMechanicId(stored); return; }
    const assigned = mechanics.filter((m) => m.assigned);
    if (assigned.length === 1) setMechanicId(assigned[0].id);
  }, [mechanics, rememberKey]);

  useEffect(() => () => {
    queueRef.current.forEach((i) => { if (i.preview) URL.revokeObjectURL(i.preview); });
  }, []);

  const uploaded = queue.filter((i) => i.status === "done").map((i) => i.photo as WoPhoto);
  const pendingCount = queue.filter((i) => ["waiting", "resizing", "uploading"].includes(i.status)).length;
  const addedCounts = countByStage(uploaded);
  const counts: StageCounts = {
    BEFORE: baseCounts.BEFORE + addedCounts.BEFORE,
    FINDING: baseCounts.FINDING + addedCounts.FINDING,
    AFTER: baseCounts.AFTER + addedCounts.AFTER,
  };
  const total = counts.BEFORE + counts.FINDING + counts.AFTER;
  const full = total + pendingCount >= limit;
  const needsName = !!mechanics && !mechanicId;

  const patch = (key: string, change: Partial<QueueItem>) =>
    setQueue((q) => q.map((i) => (i.key === key ? { ...i, ...change } : i)));

  const runQueue = async () => {
    if (running.current) return;
    running.current = true;
    try {
      for (;;) {
        // The list shows newest first; send oldest first.
        const next = [...queueRef.current].reverse().find((i) => i.status === "waiting");
        if (!next) break;
        patch(next.key, { status: "resizing", progress: 0, error: undefined });
        let file = next.file;
        try { file = await prepareForUpload(next.file); } catch { /* send the original */ }
        const preview = next.preview ?? URL.createObjectURL(file);
        patch(next.key, { status: "uploading", preview });
        // queueRef is refreshed on render; mark locally too so the loop moves on.
        queueRef.current = queueRef.current.map((i) => (i.key === next.key ? { ...i, status: "uploading" } : i));
        try {
          const photo = await upload(file, next.stage, next.caption, mechanicId || null,
            (f) => patch(next.key, { progress: f }));
          patch(next.key, { status: "done", progress: 1, photo });
          queueRef.current = queueRef.current.map((i) => (i.key === next.key ? { ...i, status: "done" } : i));
        } catch (err) {
          const message = err instanceof Error ? err.message : "Gagal mengirim foto.";
          patch(next.key, { status: "error", error: message });
          queueRef.current = queueRef.current.map((i) => (i.key === next.key ? { ...i, status: "error" } : i));
        }
      }
    } finally {
      running.current = false;
    }
  };

  const addFiles = (list: FileList | null) => {
    setNotice(null);
    if (!list || list.length === 0) return;
    if (needsName) { setNotice("Pilih nama Anda dulu."); return; }
    const room = Math.max(0, limit - total - pendingCount);
    const files = Array.from(list).slice(0, room);
    if (files.length < list.length) setNotice(`Batas ${limit} foto per Work Order — ${list.length - files.length} foto tidak dikirim.`);
    const items: QueueItem[] = files.map((file, n) => ({
      key: `${Date.now()}-${n}-${file.name}`, file, preview: null, stage, caption: caption.trim(),
      status: "waiting", progress: 0,
    }));
    queueRef.current = [...items.reverse(), ...queueRef.current];
    setQueue(queueRef.current);
    setCaption("");
    if (cameraRef.current) cameraRef.current.value = "";
    if (galleryRef.current) galleryRef.current.value = "";
    void runQueue();
  };

  const retry = (key: string) => {
    queueRef.current = queueRef.current.map((i) => (i.key === key ? { ...i, status: "waiting", error: undefined } : i));
    setQueue(queueRef.current);
    void runQueue();
  };

  const undo = async (item: QueueItem) => {
    if (!remove || !item.photo) return;
    if (!window.confirm("Hapus foto ini?")) return;
    try {
      await remove(item.photo);
      patch(item.key, { status: "removed" });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Gagal menghapus foto.");
    }
  };

  const pickName = (id: string) => { setMechanicId(id); writeStored(rememberKey, id); setNotice(null); };
  const activeStage = PHOTO_STAGES.find((s) => s.key === stage)!;
  const label: React.CSSProperties = { fontSize: 13, fontWeight: 600, color: "var(--steel)" };
  const visible = queue.filter((i) => i.status !== "removed");

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ background: "var(--workshop)", color: "#fff", borderRadius: 12, padding: "14px 16px", display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ fontSize: 11, fontWeight: 600, letterSpacing: 1, textTransform: "uppercase", opacity: 0.85 }}>Foto untuk kendaraan</div>
        <div className="mono" style={{ fontSize: 32, fontWeight: 600, letterSpacing: 1, lineHeight: 1.15, overflowWrap: "anywhere" }}>{plate}</div>
        <div style={{ fontSize: 14, opacity: 0.9 }}>{vehicleModel || "—"} · <span className="mono">WO #{woNumber}</span></div>
      </div>

      {mechanics ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div id="who-label" style={label}>Siapa yang memotret?</div>
          {mechanics.length === 0 ? (
            <p style={{ fontSize: 13.5, color: "var(--danger)" }}>Belum ada mekanik aktif di bengkel ini. Minta admin menambahkannya.</p>
          ) : (
            <div role="radiogroup" aria-labelledby="who-label" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {mechanics.map((m) => {
                const on = m.id === mechanicId;
                return (
                  <button key={m.id} type="button" role="radio" aria-checked={on} onClick={() => pickName(m.id)}
                    style={{ flex: "1 1 auto", minWidth: 96, height: 44, borderRadius: 10, font: "inherit", fontSize: 15, fontWeight: 600, cursor: "pointer",
                      background: on ? "var(--ink)" : "var(--paper-3)", color: on ? "#fff" : "var(--ink)", border: `1px solid ${on ? "var(--ink)" : "var(--paper-2)"}` }}>
                    {m.name}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      ) : mechanicName ? (
        <div style={{ fontSize: 13.5, color: "var(--steel)" }}>Difoto oleh <strong style={{ color: "var(--ink)" }}>{mechanicName}</strong></div>
      ) : null}

      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <div id="stage-label" style={label}>Tahap</div>
        <div role="radiogroup" aria-labelledby="stage-label"
          style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 4, background: "var(--paper-2)", padding: 4, borderRadius: 10 }}>
          {PHOTO_STAGES.map((s) => {
            const on = s.key === stage;
            const tone = stageTone(s.key);
            return (
              <button key={s.key} type="button" role="radio" aria-checked={on} onClick={() => setStage(s.key)}
                style={{ height: 44, border: 0, borderRadius: 8, font: "inherit", fontSize: 14, fontWeight: 600, cursor: "pointer",
                  background: on ? (s.key === "BEFORE" ? "#fff" : tone.bg) : "transparent", color: on ? tone.ink : "#3E4850",
                  boxShadow: on ? "0 1px 2px rgba(0,0,0,0.12)" : "none" }}>
                {s.label} <span className="mono" style={{ fontSize: 12, opacity: 0.75 }}>{counts[s.key]}</span>
              </button>
            );
          })}
        </div>
        <div style={{ fontSize: 12.5, color: "var(--steel)" }}>{activeStage.hint}</div>
      </div>

      <input
        className="input" value={caption} maxLength={200} onChange={(e) => setCaption(e.target.value)}
        placeholder="Keterangan foto berikutnya (opsional)" aria-label="Keterangan foto berikutnya" style={{ height: 44 }}
      />

      <div style={{ display: "flex", gap: 8 }}>
        <label style={{ flex: 1, height: 56, borderRadius: 12, background: full || needsName ? "var(--steel-lt)" : "var(--rust)", color: "#fff",
          fontSize: 16, fontWeight: 600, display: "flex", alignItems: "center", justifyContent: "center", gap: 10, cursor: full || needsName ? "not-allowed" : "pointer" }}>
          <Camera size={22} /> Ambil Foto
          <input ref={cameraRef} type="file" accept="image/*" capture="environment" disabled={full || needsName}
            onChange={(e) => addFiles(e.target.files)} style={{ display: "none" }} />
        </label>
        <label aria-label="Pilih dari galeri" title="Pilih dari galeri"
          style={{ width: 56, height: 56, borderRadius: 12, border: "1px solid var(--paper-2)", background: "var(--paper-3)", color: "var(--ink)",
            display: "flex", alignItems: "center", justifyContent: "center", cursor: full || needsName ? "not-allowed" : "pointer", opacity: full || needsName ? 0.5 : 1 }}>
          <ImagePlus size={22} />
          <input ref={galleryRef} type="file" accept="image/*" multiple disabled={full || needsName}
            onChange={(e) => addFiles(e.target.files)} style={{ display: "none" }} />
        </label>
      </div>

      {notice && <div role="alert" style={{ background: "var(--hazard-light)", color: "var(--hazard-ink)", padding: "9px 12px", borderRadius: 8, fontSize: 13.5 }}>{notice}</div>}
      {full && <div style={{ fontSize: 13, color: "var(--steel)" }}>Batas {limit} foto untuk Work Order ini sudah tercapai.</div>}

      {visible.length > 0 && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13 }}>
            <span style={{ fontWeight: 600, color: "var(--steel)" }}>Kiriman barusan</span>
            <span className="mono" style={{ color: "var(--steel)" }}>
              {visible.filter((i) => i.status === "done").length} dari {visible.length} terkirim
            </span>
          </div>
          {visible.map((item) => {
            const tone = stageTone(item.stage);
            const pct = Math.round(item.progress * 100);
            return (
              <div key={item.key} style={{ display: "flex", gap: 10, alignItems: "center", background: "var(--paper-3)", border: "1px solid var(--paper-2)", borderRadius: 10, padding: 8 }}>
                <div style={{ width: 52, height: 52, flex: "0 0 52px", borderRadius: 6, overflow: "hidden", background: tone.tile }}>
                  {item.preview && (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={item.preview} alt="" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                  )}
                </div>
                <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 5 }}>
                  <div style={{ fontSize: 14, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    <span style={{ color: tone.ink, fontWeight: 600 }}>{PHOTO_STAGES.find((s) => s.key === item.stage)?.label}</span>
                    {item.caption ? ` · ${item.caption}` : ""}
                  </div>
                  <div style={{ height: 4, background: "var(--paper-2)", borderRadius: 2, overflow: "hidden" }}>
                    <div style={{ height: 4, width: `${item.status === "done" ? 100 : pct}%`, background: item.status === "error" ? "var(--danger)" : item.status === "done" ? "var(--workshop)" : "var(--rust)", transition: "width 0.2s" }} />
                  </div>
                  <div className="mono" style={{ fontSize: 12, color: item.status === "error" ? "var(--danger)" : "var(--steel)" }}>
                    {item.status === "waiting" && "Menunggu…"}
                    {item.status === "resizing" && "Mengecilkan foto…"}
                    {item.status === "uploading" && `Mengirim ${pct}%`}
                    {item.status === "done" && `Terkirim · ${Math.round((item.photo?.size_bytes ?? 0) / 1024)} KB`}
                    {item.status === "error" && item.error}
                  </div>
                </div>
                {item.status === "error" && (
                  <button type="button" onClick={() => retry(item.key)} aria-label="Coba kirim lagi"
                    style={{ width: 44, height: 44, border: 0, background: "none", color: "var(--rust-dark)", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer" }}>
                    <RotateCcw size={18} />
                  </button>
                )}
                {item.status === "done" && remove && (
                  <button type="button" onClick={() => undo(item)} aria-label="Hapus foto ini"
                    style={{ width: 44, height: 44, border: 0, background: "none", color: "var(--steel)", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer" }}>
                    <Trash2 size={17} />
                  </button>
                )}
                {(item.status === "resizing" || item.status === "uploading") && (
                  <Loader2 size={16} style={{ animation: "spin 1s linear infinite", color: "var(--steel)", marginRight: 12 }} />
                )}
              </div>
            );
          })}
          <p style={{ fontSize: 12, color: "var(--steel)" }}>
            Foto dikecilkan otomatis di HP sebelum dikirim. Salah foto? Tekan ikon tempat sampah — bisa dalam 10 menit.
          </p>
        </div>
      )}
    </div>
  );
}
