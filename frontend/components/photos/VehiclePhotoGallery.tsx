"use client";
// =============================================================================
// === frontend/components/photos/VehiclePhotoGallery.tsx ===
// =============================================================================
// 13 Dec 2026 — Pak Made: photos must be easy for the shop owner to find,
// "dalam bentuk antarmuka/UI atau folder yang mudah dimengerti".
// On the vehicle page: one folder per visit (Work Order), newest first —
// date, WO number, how many photos, who worked on it. Open a folder to
// see its photos by stage, download them all, or jump to the WO.
import {
  API_BASE, photoApiMessage, saveBlob, VehiclePhotoFolder, WoPhotoList, workOrderPhotosApi,
} from "@/lib/api/workOrderPhotos";
import { formatDateID } from "@/lib/format";
import { photoSrc } from "@/lib/woPhotos";
import { Camera, Download, Folder, FolderOpen, Loader2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import PhotoGrid, { orderedPhotos } from "./PhotoGrid";
import PhotoLightbox from "./PhotoLightbox";

export default function VehiclePhotoGallery({ vehicleId, plate }: { vehicleId: string; plate: string }) {
  const [folders, setFolders] = useState<VehiclePhotoFolder[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [content, setContent] = useState<WoPhotoList | null>(null);
  const [loadingContent, setLoadingContent] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [zipping, setZipping] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadFolders = useCallback(() => {
    workOrderPhotosApi.vehicleFolders(vehicleId)
      .then((list) => {
        setFolders(list);
        setSelected((cur) => (cur && list.some((f) => f.id === cur) ? cur : list[0]?.id ?? null));
      })
      .catch((err) => { setFolders([]); setError(photoApiMessage(err, "Gagal memuat galeri foto.")); });
  }, [vehicleId]);

  useEffect(() => { loadFolders(); }, [loadFolders]);

  const loadContent = useCallback((woId: string) => {
    setLoadingContent(true);
    workOrderPhotosApi.list(woId)
      .then((d) => { setContent(d); setError(null); })
      .catch((err) => setError(photoApiMessage(err, "Gagal memuat foto.")))
      .finally(() => setLoadingContent(false));
  }, []);

  useEffect(() => { if (selected) loadContent(selected); else setContent(null); }, [selected, loadContent]);

  const folder = folders?.find((f) => f.id === selected) ?? null;
  const sorted = content ? orderedPhotos(content.photos) : [];

  const downloadZip = async () => {
    if (!folder) return;
    setZipping(true); setError(null);
    try {
      const { blob, filename } = await workOrderPhotosApi.downloadZip(folder.id);
      saveBlob(blob, filename);
    } catch (err) {
      setError(photoApiMessage(err, "Gagal mengunduh foto."));
    } finally {
      setZipping(false);
    }
  };

  return (
    <div style={{ marginBottom: 24 }}>
      <h2 style={{ fontSize: 17, fontWeight: 700, marginBottom: 14, display: "flex", alignItems: "center", gap: 8 }}>
        <Camera size={16} /> Galeri Foto
        {folders && folders.length > 0 && (
          <span style={{ fontSize: 13, fontWeight: 500, color: "var(--steel)" }}>
            · {folders.length} kunjungan · {folders.reduce((n, f) => n + f.photo_count, 0)} foto
          </span>
        )}
      </h2>

      {error && <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "8px 12px", borderRadius: 5, fontSize: 13, marginBottom: 12 }}>{error}</div>}

      {folders === null ? (
        <div className="card" style={{ color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /></div>
      ) : folders.length === 0 ? (
        <div className="card" style={{ textAlign: "center", color: "var(--steel)", padding: 24, fontSize: 13.5 }}>
          Belum ada foto untuk kendaraan ini. Foto dari mekanik muncul di sini, dikelompokkan per kunjungan (Work Order).
        </div>
      ) : (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 16, alignItems: "flex-start" }}>
          <nav aria-label="Folder per kunjungan" style={{ flex: "1 1 240px", maxWidth: 300, display: "flex", flexDirection: "column", gap: 8 }}>
            {folders.map((f) => {
              const on = f.id === selected;
              return (
                <button key={f.id} type="button" onClick={() => setSelected(f.id)} aria-current={on ? "true" : undefined}
                  style={{ display: "flex", gap: 12, alignItems: "center", width: "100%", padding: "10px 12px", borderRadius: 10, cursor: "pointer", font: "inherit", textAlign: "left",
                    background: on ? "var(--workshop)" : "var(--paper-3)", color: on ? "#fff" : "var(--ink)", border: `1px solid ${on ? "var(--workshop)" : "var(--paper-2)"}` }}>
                  <span style={{ width: 44, height: 44, flex: "0 0 44px", borderRadius: 6, overflow: "hidden", background: on ? "rgba(255,255,255,0.15)" : "var(--paper-2)", display: "flex", alignItems: "center", justifyContent: "center" }}>
                    {f.cover_thumb_url ? (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={photoSrc(f.cover_thumb_url, API_BASE)} alt="" loading="lazy" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
                    ) : on ? <FolderOpen size={20} /> : <Folder size={20} />}
                  </span>
                  <span style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 0 }}>
                    <span style={{ fontSize: 14, fontWeight: 600 }}>{formatDateID(f.date)}</span>
                    <span className="mono" style={{ fontSize: 12, opacity: 0.85 }}>WO #{f.number} · {f.photo_count} foto</span>
                    {f.mechanic_name && <span style={{ fontSize: 12, opacity: 0.85, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{f.mechanic_name}</span>}
                  </span>
                </button>
              );
            })}
          </nav>

          <section className="card" style={{ flex: "999 1 480px", minWidth: 0, display: "flex", flexDirection: "column", gap: 14 }}>
            {folder && (
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <div>
                  <div style={{ fontSize: 16, fontWeight: 600 }}>
                    {formatDateID(folder.date)} <span className="mono" style={{ fontSize: 13, fontWeight: 500, color: "var(--steel)" }}>· WO #{folder.number} · {folder.status_label}</span>
                  </div>
                  {folder.mechanic_name && <div style={{ fontSize: 13, color: "var(--steel)" }}>Mekanik: {folder.mechanic_name}</div>}
                </div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  <Link href={`/dashboard/work-order-detail?id=${folder.id}`} className="btn-ghost" style={{ fontSize: 13, padding: "7px 12px" }}>Buka WO</Link>
                  <button type="button" className="btn-rust" onClick={downloadZip} disabled={zipping} style={{ fontSize: 13, padding: "7px 12px" }}>
                    {zipping ? <Loader2 size={13} style={{ animation: "spin 1s linear infinite" }} /> : <Download size={14} />} Unduh semua (.zip)
                  </button>
                </div>
              </div>
            )}
            {loadingContent && !content ? (
              <Loader2 size={16} style={{ animation: "spin 1s linear infinite", color: "var(--steel)" }} />
            ) : content ? (
              <PhotoGrid photos={content.photos} apiBase={API_BASE} onOpen={setOpenId} minTile={120} />
            ) : null}
          </section>
        </div>
      )}

      {openId && content && (
        <PhotoLightbox
          photos={sorted} photoId={openId} apiBase={API_BASE} plate={plate}
          onClose={() => setOpenId(null)} onChangePhoto={setOpenId}
          onUpdate={async (photo, payload) => {
            await workOrderPhotosApi.update(photo.id, payload);
            if (selected) loadContent(selected);
            loadFolders();
          }}
          onDelete={async (photo) => {
            await workOrderPhotosApi.remove(photo.id);
            setOpenId(null);
            if (selected) loadContent(selected);
            loadFolders();
          }}
        />
      )}
    </div>
  );
}
