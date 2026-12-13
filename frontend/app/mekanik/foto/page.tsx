"use client";
// =============================================================================
// === frontend/app/mekanik/foto/page.tsx ===
// =============================================================================
// 13 Dec 2026 — a logged-in mechanic's upload screen for one of THEIR
// Work Orders: /mekanik/foto?wo=<id> (from the "Foto" button on the
// mechanic dashboard). Same screen as the QR card, but the name is
// known, and the photos already on this Work Order are shown below.
import PhotoCapture from "@/components/photos/PhotoCapture";
import PhotoGrid, { orderedPhotos } from "@/components/photos/PhotoGrid";
import PhotoLightbox from "@/components/photos/PhotoLightbox";
import { MechanicApiError, mechanicPortalApi, MechanicWoPhotos, mechanicTokenStorage } from "@/lib/api/mechanicPortal";
import { ArrowLeft, Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

function MechanicPhotoContent() {
  const router = useRouter();
  const woId = useSearchParams().get("wo") ?? "";
  const [data, setData] = useState<MechanicWoPhotos | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [captureKey, setCaptureKey] = useState(0);

  const load = useCallback(async () => {
    if (!mechanicTokenStorage.get()) { router.replace("/mekanik/login"); return; }
    if (!woId) { setError("Work Order tidak dipilih."); return; }
    try {
      setData(await mechanicPortalApi.photos(woId));
      setError(null);
    } catch (err) {
      if (err instanceof MechanicApiError && err.status === 401) { router.replace("/mekanik/login"); return; }
      setError(err instanceof MechanicApiError ? err.message : "Gagal memuat Work Order.");
    }
  }, [router, woId]);

  useEffect(() => { load(); }, [load]);

  const sorted = data ? orderedPhotos(data.photos) : [];

  return (
    <div style={{ minHeight: "100vh", background: "var(--paper)", display: "flex", justifyContent: "center" }}>
      <div style={{ width: "100%", maxWidth: 480, display: "flex", flexDirection: "column" }}>
        <header style={{ display: "flex", alignItems: "center", gap: 6, padding: "8px 10px", background: "var(--paper-3)", borderBottom: "1px solid var(--paper-2)" }}>
          <Link href="/mekanik" aria-label="Kembali ke dashboard"
            style={{ width: 44, height: 44, display: "flex", alignItems: "center", justifyContent: "center", color: "var(--ink)" }}>
            <ArrowLeft size={20} />
          </Link>
          <h1 style={{ fontSize: 17, fontWeight: 600 }}>Upload foto</h1>
        </header>

        <main style={{ padding: "14px 16px 32px", display: "flex", flexDirection: "column", gap: 18 }}>
          {error ? (
            <div className="card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <p style={{ fontSize: 14 }}>{error}</p>
              <Link href="/mekanik" className="btn-ghost" style={{ alignSelf: "flex-start" }}>Kembali</Link>
            </div>
          ) : !data ? (
            <div style={{ padding: 48, textAlign: "center", color: "var(--steel)" }}>
              <Loader2 size={22} style={{ animation: "spin 1s linear infinite" }} />
            </div>
          ) : (
            <>
              <PhotoCapture
                key={captureKey}
                plate={data.work_order.plate_number}
                vehicleModel={data.work_order.vehicle_model}
                woNumber={data.work_order.number}
                initialCounts={data.counts}
                limit={data.limit}
                mechanicName={data.mechanic.name}
                upload={async (file, stage, caption, _m, onProgress) => {
                  const photo = await mechanicPortalApi.uploadPhoto(woId, file, stage, caption, onProgress);
                  setData((d) => (d ? { ...d, photos: [...d.photos, photo] } : d));
                  return photo;
                }}
                remove={async (photo) => {
                  await mechanicPortalApi.deletePhoto(photo.id);
                  setData((d) => (d ? { ...d, photos: d.photos.filter((p) => p.id !== photo.id) } : d));
                }}
              />

              <section style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h2 style={{ fontSize: 12, fontWeight: 600, letterSpacing: 0.8, textTransform: "uppercase", color: "var(--steel)" }}>
                    Semua foto WO ini · {data.photos.length}
                  </h2>
                  <button type="button" onClick={() => { setCaptureKey((k) => k + 1); load(); }}
                    style={{ minHeight: 36, background: "none", border: 0, color: "var(--rust-dark)", font: "inherit", fontSize: 13, fontWeight: 600, cursor: "pointer" }}>
                    Perbarui
                  </button>
                </div>
                <PhotoGrid photos={data.photos} apiBase={API_BASE} onOpen={setOpenId} minTile={96}
                  emptyText="Belum ada foto. Mulai dengan foto Sebelum." />
              </section>
            </>
          )}
        </main>
      </div>

      {data && openId && (
        <PhotoLightbox
          photos={sorted} photoId={openId} apiBase={API_BASE} plate={data.work_order.plate_number}
          onClose={() => setOpenId(null)} onChangePhoto={setOpenId}
          onDelete={sorted.find((p) => p.id === openId)?.can_delete ? async (photo) => {
            await mechanicPortalApi.deletePhoto(photo.id);
            setOpenId(null);
            setData((d) => (d ? { ...d, photos: d.photos.filter((p) => p.id !== photo.id) } : d));
          } : undefined}
        />
      )}
    </div>
  );
}

export default function MechanicPhotoPage() {
  return (
    <Suspense fallback={null}>
      <MechanicPhotoContent />
    </Suspense>
  );
}
