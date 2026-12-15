"use client";
// =============================================================================
// === frontend/components/photos/WorkOrderPhotosPanel.tsx ===
// =============================================================================
// 13 Dec 2026 — "Foto Kendaraan" on the Work Order detail page (owner).
//   Left:  the QR card for mechanics' phones — show, print, copy link,
//          make a new code (old one stops working at once).
//   Right: photos grouped Sebelum / Temuan / Sesudah (thumbnails only),
//          owner upload, "Unduh semua (.zip)", lightbox with download,
//          change stage/caption and delete.
import { useAuth } from "@/context/AuthContext";
import {
  API_BASE, photoApiMessage, saveBlob, WoPhotoLink, WoPhotoList, workOrderPhotosApi,
} from "@/lib/api/workOrderPhotos";
import { prepareForUpload } from "@/lib/imageResize";
import { printQrCard } from "@/lib/printQrCard";
import { formatBytes, PHOTO_STAGES, PhotoStage } from "@/lib/woPhotos";
import { Camera, Copy, Download, Loader2, Printer, QrCode as QrIcon, RotateCcw, Upload } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import PhotoGrid, { orderedPhotos } from "./PhotoGrid";
import PhotoLightbox from "./PhotoLightbox";
import QrCode from "./QrCode";

const ACTIVE = ["OPEN", "IN_PROGRESS", "QC"];

type Filter = "ALL" | PhotoStage;

function QrPanel({
  workOrderId, woStatus, plate, vehicleModel, woNumber,
}: { workOrderId: string; woStatus: string; plate: string; vehicleModel: string; woNumber: string }) {
  const { organization } = useAuth();
  const [link, setLink] = useState<WoPhotoLink | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const active = ACTIVE.includes(woStatus);

  useEffect(() => {
    workOrderPhotosApi.getLink(workOrderId).then(setLink).catch(() => setLink(null)).finally(() => setLoading(false));
  }, [workOrderId, woStatus]);

  const ensure = async (regenerate: boolean) => {
    if (regenerate && !window.confirm("Buat kode QR baru? Kartu QR yang lama langsung tidak berlaku — cetak kartu yang baru.")) return;
    setBusy(true); setMessage(null);
    try { setLink(await workOrderPhotosApi.ensureLink(workOrderId, regenerate)); }
    catch (err) { setMessage(photoApiMessage(err, "Gagal membuat kode QR.")); }
    finally { setBusy(false); }
  };

  const print = () => {
    if (!link) return;
    const ok = printQrCard({ shopName: organization?.name ?? "", plate, vehicleModel, woNumber, rows: link.qr });
    if (!ok) setMessage("Jendela cetak diblokir browser — izinkan pop-up untuk halaman ini.");
  };

  const copy = async () => {
    if (!link) return;
    try { await navigator.clipboard.writeText(link.url); setMessage("Tautan disalin."); }
    catch { setMessage("Gagal menyalin — tekan lama tautan di bawah QR untuk menyalin."); }
  };

  const btn: React.CSSProperties = { flex: "1 1 auto", justifyContent: "center", fontSize: 13, padding: "8px 10px" };

  return (
    <aside className="wop-qr" style={{ flex: "1 1 250px", maxWidth: 300, background: "var(--paper)", border: "1px solid var(--paper-2)", borderRadius: 10, padding: 16, display: "flex", flexDirection: "column", gap: 12, boxSizing: "border-box" }}>
      <div style={{ fontSize: 11.5, fontWeight: 600, letterSpacing: 0.8, textTransform: "uppercase", color: "var(--steel)" }}>Upload dari HP mekanik</div>
      {loading ? (
        <Loader2 size={16} style={{ animation: "spin 1s linear infinite", color: "var(--steel)" }} />
      ) : !active ? (
        <p style={{ fontSize: 13, color: "var(--steel)", lineHeight: 1.5 }}>
          Kode QR nonaktif — Work Order ini sudah {woStatus === "DONE" ? "selesai" : "dibatalkan"}. Foto masih bisa diunggah dari sini.
        </p>
      ) : !link ? (
        <>
          <p style={{ fontSize: 13, color: "var(--steel)", lineHeight: 1.5 }}>
            Buat kode QR untuk WO ini. Mekanik scan dengan kamera HP — langsung ke halaman upload untuk <strong className="mono">{plate}</strong>, tanpa login.
          </p>
          <button type="button" className="btn-rust" onClick={() => ensure(false)} disabled={busy} style={{ justifyContent: "center" }}>
            {busy ? <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> : <QrIcon size={15} />} Tampilkan kode QR
          </button>
        </>
      ) : (
        <>
          <div style={{ background: "#fff", border: "1px solid var(--paper-2)", borderRadius: 8, padding: 10, display: "flex", justifyContent: "center" }}>
            <QrCode rows={link.qr} size={176} label={`Kode QR upload foto WO #${woNumber}`} />
          </div>
          <p style={{ fontSize: 13, lineHeight: 1.5 }}>
            Scan dengan kamera HP → upload foto untuk <strong className="mono">{plate}</strong>. Tanpa login.
          </p>
          <div style={{ fontSize: 12.5, color: "var(--workshop)", background: "var(--workshop-lt)", borderRadius: 6, padding: "7px 9px" }}>
            Aktif sampai WO ditutup{link.upload_count > 0 ? ` · ${link.upload_count} foto lewat QR` : ""}
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <button type="button" className="btn-rust" onClick={print} style={btn}><Printer size={14} /> Cetak kartu</button>
            <button type="button" className="btn-ghost" onClick={copy} style={btn}><Copy size={14} /> Salin tautan</button>
            <button type="button" className="btn-ghost" onClick={() => ensure(true)} disabled={busy} style={btn}>
              {busy ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : <RotateCcw size={13} />} Buat ulang kode
            </button>
          </div>
          <p style={{ fontSize: 11.5, color: "var(--steel)", lineHeight: 1.45 }}>Buat ulang = kode lama langsung tidak berlaku (mis. kartu hilang).</p>
        </>
      )}
      {message && <div role="status" style={{ fontSize: 12.5, color: "var(--ink-soft)" }}>{message}</div>}
    </aside>
  );
}

export default function WorkOrderPhotosPanel({
  workOrderId, woStatus, plate, woNumber,
}: { workOrderId: string; woStatus: string; plate: string; woNumber: string }) {
  const [data, setData] = useState<WoPhotoList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("ALL");
  const [openId, setOpenId] = useState<string | null>(null);
  const [uploadStage, setUploadStage] = useState<PhotoStage>("BEFORE");
  const [progress, setProgress] = useState<string | null>(null);
  const [zipping, setZipping] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    workOrderPhotosApi.list(workOrderId)
      .then((d) => { setData(d); setError(null); })
      .catch((err) => setError(photoApiMessage(err, "Gagal memuat foto.")));
  }, [workOrderId]);

  useEffect(() => { load(); }, [load, woStatus]);

  // 15 Dec 2026 — arriving with #foto ("Foto ke WO"): once the photos are in
  // (the sections above have drawn by then and won't push this down any
  // more), bring the panel to the top. Only on the first load.
  const jumped = useRef(false);
  useEffect(() => {
    if (!data || jumped.current || typeof window === "undefined" || window.location.hash !== "#foto") return;
    jumped.current = true;
    const id = window.requestAnimationFrame(() => document.getElementById("foto")?.scrollIntoView({ block: "start" }));
    return () => window.cancelAnimationFrame(id);
  }, [data]);

  const photos = data?.photos ?? [];
  const shown = filter === "ALL" ? photos : photos.filter((p) => p.stage === filter);
  const sorted = orderedPhotos(shown);

  const onFiles = async (list: FileList | null) => {
    if (!list || list.length === 0) return;
    const files = Array.from(list);
    setError(null);
    let ok = 0;
    for (let i = 0; i < files.length; i++) {
      setProgress(`Mengunggah ${i + 1} dari ${files.length}…`);
      try {
        const prepared = await prepareForUpload(files[i]);
        await workOrderPhotosApi.upload(workOrderId, prepared, uploadStage, "", (f) =>
          setProgress(`Mengunggah ${i + 1} dari ${files.length}… ${Math.round(f * 100)}%`));
        ok++;
      } catch (err) {
        setError(`${files[i].name}: ${photoApiMessage(err, "gagal diunggah.")}`);
      }
    }
    setProgress(null);
    if (fileRef.current) fileRef.current.value = "";
    if (ok) load();
  };

  const downloadZip = async () => {
    setZipping(true); setError(null);
    try {
      const { blob, filename } = await workOrderPhotosApi.downloadZip(workOrderId);
      saveBlob(blob, filename);
    } catch (err) {
      setError(photoApiMessage(err, "Gagal mengunduh foto."));
    } finally {
      setZipping(false);
    }
  };

  const chip = (on: boolean): React.CSSProperties => ({
    height: 32, padding: "0 12px", borderRadius: 999, font: "inherit", fontSize: 13, cursor: "pointer",
    background: on ? "var(--ink)" : "var(--paper-3)", color: on ? "#fff" : "var(--ink)", border: `1px solid ${on ? "var(--ink)" : "var(--paper-2)"}`,
  });

  return (
    // 15 Dec 2026 — id="foto": "Foto ke WO" (Ringkasan, phones) and the
    // camera button in the WO action bar jump here. On phones the photos and
    // the upload button come first and the QR card for mechanics follows
    // (.wop-* in globals.css) — Made on his phone takes the photo himself.
    <div className="card wop" id="foto" style={{ marginBottom: 20 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 700 }}>
          <Camera size={15} /> Foto Kendaraan
          {data && <span className="mono" style={{ fontSize: 12, fontWeight: 500, color: "var(--steel)" }}>{photos.length} foto · {formatBytes(data.total_bytes)}</span>}
        </div>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 18, alignItems: "flex-start" }}>
        <QrPanel workOrderId={workOrderId} woStatus={woStatus} plate={plate}
          vehicleModel={data?.work_order.vehicle_model ?? ""} woNumber={woNumber} />

        <section className="wop-main" style={{ flex: "999 1 420px", minWidth: 0, display: "flex", flexDirection: "column", gap: 14 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <div role="group" aria-label="Filter tahap" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              <button type="button" style={chip(filter === "ALL")} onClick={() => setFilter("ALL")}>
                Semua <span className="mono" style={{ opacity: 0.75 }}>{photos.length}</span>
              </button>
              {PHOTO_STAGES.map((s) => (
                <button key={s.key} type="button" style={chip(filter === s.key)} onClick={() => setFilter(s.key)}>
                  {s.label} <span className="mono" style={{ opacity: 0.75 }}>{data?.counts[s.key] ?? 0}</span>
                </button>
              ))}
            </div>
            <div className="wop-tools" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              {data?.can_upload && (
                <>
                  <select className="input" aria-label="Tahap untuk foto yang diunggah" value={uploadStage}
                    onChange={(e) => setUploadStage(e.target.value as PhotoStage)} style={{ width: 120, fontSize: 13 }}>
                    {PHOTO_STAGES.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                  </select>
                  <label className="btn-ghost wop-upload" style={{ fontSize: 13, padding: "7px 12px", cursor: progress ? "wait" : "pointer", color: "var(--rust-dark)", borderColor: "var(--rust)" }}>
                    {/* On a phone the picker offers the camera or the gallery. */}
                    <Upload size={14} /> Unggah foto
                    <input ref={fileRef} type="file" accept="image/*" multiple disabled={!!progress}
                      onChange={(e) => onFiles(e.target.files)} style={{ display: "none" }} />
                  </label>
                </>
              )}
              {photos.length > 0 && (
                <button type="button" className="btn-ghost wop-zip" onClick={downloadZip} disabled={zipping} style={{ fontSize: 13, padding: "7px 12px" }}>
                  {zipping ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : <Download size={14} />} Unduh semua (.zip)
                </button>
              )}
            </div>
          </div>

          {progress && <div role="status" style={{ fontSize: 13, color: "var(--steel)", display: "flex", gap: 8, alignItems: "center" }}>
            <Loader2 size={14} style={{ animation: "spin 1s linear infinite" }} /> {progress}
          </div>}
          {error && <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "8px 12px", borderRadius: 5, fontSize: 13 }}>{error}</div>}

          {!data ? (
            !error && <Loader2 size={16} style={{ animation: "spin 1s linear infinite", color: "var(--steel)" }} />
          ) : (
            <PhotoGrid photos={shown} apiBase={API_BASE} onOpen={setOpenId}
              emptyText={filter === "ALL"
                ? "Belum ada foto. Mekanik bisa upload lewat kode QR, atau tekan “Unggah foto”."
                : "Belum ada foto di tahap ini."} />
          )}
        </section>
      </div>

      {openId && data && (
        <PhotoLightbox
          photos={sorted} photoId={openId} apiBase={API_BASE} plate={plate}
          onClose={() => setOpenId(null)} onChangePhoto={setOpenId}
          onUpdate={async (photo, payload) => {
            const updated = await workOrderPhotosApi.update(photo.id, payload);
            setData((d) => d ? { ...d, photos: d.photos.map((p) => (p.id === updated.id ? updated : p)) } : d);
            load();
          }}
          onDelete={async (photo) => {
            await workOrderPhotosApi.remove(photo.id);
            const index = sorted.findIndex((p) => p.id === photo.id);
            const next = sorted[index + 1] ?? sorted[index - 1];
            setOpenId(next && next.id !== photo.id ? next.id : null);
            load();
          }}
        />
      )}
    </div>
  );
}
