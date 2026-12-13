"use client";
// =============================================================================
// === frontend/components/photos/PhotoLightbox.tsx ===
// =============================================================================
// 13 Dec 2026 — one photo at full size (the 1600 px WebP, loaded only
// now), with prev/next (buttons, arrow keys), details, and — for the
// owner — download, change stage/caption and delete.
import { formatBytes, PHOTO_STAGES, PhotoStage, photoSrc, stageTone, WoPhoto } from "@/lib/woPhotos";
import { ChevronLeft, ChevronRight, Download, Loader2, Trash2, X } from "lucide-react";
import { useEffect, useState } from "react";

function dateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("id-ID", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

const SOURCE_LABEL: Record<string, string> = { OWNER: "pemilik/admin", MECHANIC: "login mekanik", QR: "kode QR" };

export default function PhotoLightbox({
  photos, photoId, apiBase, plate, onClose, onChangePhoto, onUpdate, onDelete,
}: {
  photos: WoPhoto[];
  photoId: string;
  apiBase: string;
  plate?: string;
  onClose: () => void;
  onChangePhoto: (photoId: string) => void;
  onUpdate?: (photo: WoPhoto, payload: { stage?: PhotoStage; caption?: string }) => Promise<void>;
  onDelete?: (photo: WoPhoto) => Promise<void>;
}) {
  const index = Math.max(0, photos.findIndex((p) => p.id === photoId));
  const photo = photos[index];
  const [editing, setEditing] = useState(false);
  const [stage, setStage] = useState<PhotoStage>(photo?.stage ?? "BEFORE");
  const [caption, setCaption] = useState(photo?.caption ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setEditing(false); setError(null);
    if (photo) { setStage(photo.stage); setCaption(photo.caption); }
  }, [photo?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const go = (delta: number) => {
    if (photos.length < 2) return;
    onChangePhoto(photos[(index + delta + photos.length) % photos.length].id);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (editing) return;
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") go(-1);
      else if (e.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!photo) return null;
  const tone = stageTone(photo.stage);

  const save = async () => {
    if (!onUpdate) return;
    setBusy(true); setError(null);
    try { await onUpdate(photo, { stage, caption }); setEditing(false); }
    catch { setError("Gagal menyimpan perubahan."); }
    finally { setBusy(false); }
  };

  const remove = async () => {
    if (!onDelete || !window.confirm("Hapus foto ini? Tidak bisa dibatalkan.")) return;
    setBusy(true); setError(null);
    try { await onDelete(photo); }
    catch { setError("Gagal menghapus foto."); setBusy(false); }
  };

  const navBtn: React.CSSProperties = {
    width: 44, height: 44, flex: "0 0 44px", borderRadius: 999, border: 0, background: "rgba(255,255,255,0.12)",
    color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", cursor: "pointer",
  };
  const outlineBtn: React.CSSProperties = {
    height: 42, borderRadius: 8, border: "1px solid #4A4F56", background: "transparent", color: "#fff",
    font: "inherit", fontSize: 14, display: "flex", alignItems: "center", justifyContent: "center", gap: 8, cursor: "pointer",
  };

  return (
    <div role="dialog" aria-modal="true" aria-label={`Foto ${index + 1} dari ${photos.length}`}
      style={{ position: "fixed", inset: 0, zIndex: 200, background: "#17191C", color: "#fff", display: "flex", flexWrap: "wrap", overflowY: "auto" }}>
      <div style={{ flex: "999 1 480px", minWidth: 0, minHeight: "60vh", display: "flex", flexDirection: "column", padding: "14px 16px", gap: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <span className="mono" style={{ fontSize: 13.5, color: "#C9CED3" }}>
            {plate ? `${plate} · ` : ""}WO #{photo.work_order_number} · <span style={{ color: "#fff" }}>{index + 1} / {photos.length}</span>
          </span>
          <button type="button" onClick={onClose} aria-label="Tutup" style={{ ...navBtn, background: "transparent" }}><X size={20} /></button>
        </div>
        <div style={{ flex: 1, display: "flex", alignItems: "center", gap: 10, minHeight: 0 }}>
          <button type="button" onClick={() => go(-1)} aria-label="Foto sebelumnya" style={navBtn} disabled={photos.length < 2}><ChevronLeft size={20} /></button>
          <div style={{ flex: 1, height: "100%", minHeight: 240, display: "flex", alignItems: "center", justifyContent: "center", minWidth: 0 }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img key={photo.id} src={photoSrc(photo.full_url, apiBase)} alt={photo.caption || `Foto ${photo.stage_label}`}
              style={{ maxWidth: "100%", maxHeight: "calc(100vh - 140px)", objectFit: "contain", borderRadius: 4, background: tone.tile }} />
          </div>
          <button type="button" onClick={() => go(1)} aria-label="Foto berikutnya" style={navBtn} disabled={photos.length < 2}><ChevronRight size={20} /></button>
        </div>
      </div>

      <aside style={{ flex: "1 1 280px", maxWidth: 360, background: "#22252A", padding: "20px 18px", display: "flex", flexDirection: "column", gap: 16, boxSizing: "border-box" }}>
        <span style={{ alignSelf: "flex-start", fontSize: 11, fontWeight: 600, letterSpacing: 0.6, textTransform: "uppercase", padding: "4px 9px", borderRadius: 999, background: tone.bg, color: tone.ink }}>
          {photo.stage_label}
        </span>
        {editing ? (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <label style={{ fontSize: 12.5, color: "#A9B0B7" }} htmlFor="lb-stage">Tahap</label>
            <select id="lb-stage" className="input" value={stage} onChange={(e) => setStage(e.target.value as PhotoStage)}>
              {PHOTO_STAGES.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
            </select>
            <label style={{ fontSize: 12.5, color: "#A9B0B7" }} htmlFor="lb-caption">Keterangan</label>
            <input id="lb-caption" className="input" value={caption} maxLength={200} onChange={(e) => setCaption(e.target.value)} placeholder="mis. Kampas rem depan tipis" />
            <div style={{ display: "flex", gap: 8 }}>
              <button type="button" className="btn-rust" onClick={save} disabled={busy} style={{ flex: 1, justifyContent: "center" }}>
                {busy ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : "Simpan"}
              </button>
              <button type="button" style={{ ...outlineBtn, flex: 1 }} onClick={() => setEditing(false)}>Batal</button>
            </div>
          </div>
        ) : (
          <h2 style={{ fontSize: 19, fontWeight: 600, lineHeight: 1.3, overflowWrap: "anywhere" }}>{photo.caption || "Tanpa keterangan"}</h2>
        )}
        <dl style={{ display: "grid", gridTemplateColumns: "92px 1fr", rowGap: 8, fontSize: 13.5, margin: 0 }}>
          {plate && <><dt style={{ color: "#A9B0B7" }}>Kendaraan</dt><dd className="mono" style={{ margin: 0 }}>{plate}</dd></>}
          <dt style={{ color: "#A9B0B7" }}>Work Order</dt><dd className="mono" style={{ margin: 0 }}>#{photo.work_order_number}</dd>
          <dt style={{ color: "#A9B0B7" }}>Diambil</dt><dd style={{ margin: 0 }}>{dateTime(photo.created_at)}</dd>
          <dt style={{ color: "#A9B0B7" }}>Oleh</dt><dd style={{ margin: 0 }}>{photo.taken_by || "—"} <span style={{ color: "#A9B0B7" }}>({SOURCE_LABEL[photo.source] ?? photo.source})</span></dd>
          <dt style={{ color: "#A9B0B7" }}>Ukuran</dt><dd className="mono" style={{ margin: 0 }}>{photo.width}×{photo.height} · {formatBytes(photo.size_bytes)}</dd>
        </dl>
        {error && <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "8px 10px", borderRadius: 6, fontSize: 13 }}>{error}</div>}
        <div style={{ flex: 1 }} />
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {photo.download_url && (
            <a href={photoSrc(photo.download_url, apiBase)} style={{ ...outlineBtn, background: "#fff", color: "#22252A", border: 0, fontWeight: 600, textDecoration: "none" }}>
              <Download size={16} /> Unduh foto
            </a>
          )}
          {onUpdate && !editing && (
            <button type="button" style={outlineBtn} onClick={() => setEditing(true)}>Ubah tahap / keterangan</button>
          )}
          {onDelete && (
            <button type="button" style={{ ...outlineBtn, borderColor: "var(--danger)", color: "#F3B4AB" }} onClick={remove} disabled={busy}>
              <Trash2 size={15} /> Hapus foto
            </button>
          )}
        </div>
      </aside>
    </div>
  );
}
