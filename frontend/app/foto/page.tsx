"use client";
// =============================================================================
// === frontend/app/foto/page.tsx ===
// =============================================================================
// 13 Dec 2026 — what a phone opens after scanning a Work Order's QR card:
// /foto?t=<token>. No login; the token is the permission and only works
// while that Work Order is open. Shows the plate big, asks who's taking
// the photo (remembered on this phone), then the shared upload screen.
import PhotoCapture from "@/components/photos/PhotoCapture";
import { PhotoLinkError, PhotoLinkInfo, photoUploadLinkApi } from "@/lib/api/photoUploadLink";
import { Loader2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

function QrUploadContent() {
  const token = useSearchParams().get("t") ?? "";
  const [info, setInfo] = useState<PhotoLinkInfo | null>(null);
  const [error, setError] = useState<{ message: string; expired: boolean } | null>(null);

  useEffect(() => {
    if (!token) { setError({ message: "Link tidak lengkap. Scan ulang kode QR di kartu WO.", expired: false }); return; }
    photoUploadLinkApi.info(token)
      .then(setInfo)
      .catch((err) => setError({
        message: err instanceof PhotoLinkError ? err.message : "Kode QR tidak bisa dibuka.",
        expired: err instanceof PhotoLinkError && err.status === 410,
      }));
  }, [token]);

  return (
    <div style={{ minHeight: "100vh", background: "var(--paper)", display: "flex", justifyContent: "center" }}>
      <div style={{ width: "100%", maxWidth: 480, padding: "16px 16px 32px", display: "flex", flexDirection: "column", gap: 14 }}>
        <header style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12 }}>
          <h1 style={{ fontSize: 18, fontWeight: 700 }}>Upload foto</h1>
          {info && <span style={{ fontSize: 13, color: "var(--steel)", textAlign: "right" }}>{info.organization.name}</span>}
        </header>

        {error ? (
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <strong style={{ fontSize: 15 }}>{error.expired ? "Kode QR sudah tidak berlaku" : "Kode QR tidak bisa dibuka"}</strong>
            <p style={{ fontSize: 14, color: "var(--steel)", lineHeight: 1.5 }}>{error.message}</p>
          </div>
        ) : !info ? (
          <div style={{ padding: 48, textAlign: "center", color: "var(--steel)" }}>
            <Loader2 size={22} style={{ animation: "spin 1s linear infinite" }} />
          </div>
        ) : (
          <PhotoCapture
            plate={info.work_order.plate_number}
            vehicleModel={info.work_order.vehicle_model}
            woNumber={info.work_order.number}
            initialCounts={info.counts}
            limit={info.limit}
            mechanics={info.mechanics}
            rememberKey="arthasee_qr_photo_mechanic"
            upload={(file, stage, caption, mechanicId, onProgress) =>
              photoUploadLinkApi.upload(token, file, stage, caption, mechanicId ?? "", onProgress)}
            remove={(photo) => photoUploadLinkApi.remove(token, photo)}
          />
        )}
      </div>
    </div>
  );
}

export default function QrUploadPage() {
  return (
    <Suspense fallback={null}>
      <QrUploadContent />
    </Suspense>
  );
}
