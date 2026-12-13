// =============================================================================
// === frontend/lib/api/workOrderPhotos.ts ===
// =============================================================================
// 13 Dec 2026 — Work Order photos, OWNER side (normal owner login, the
// shared axios client). The mechanic and QR pages have their own clients
// (lib/api/mechanicPortal.ts, lib/api/photoUploadLink.ts).
import api from "../api";
import type { PhotoStage, StageCounts, WoPhoto, WoPhotoSummary } from "../woPhotos";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface WoPhotoList {
  work_order:  WoPhotoSummary;
  photos:      WoPhoto[];
  counts:      StageCounts;
  total_bytes: number;
  limit:       number;
  can_upload:  boolean;
}

export interface WoPhotoLink {
  id:           string;
  url:          string;
  qr:           string[];       // module rows, "1" = dark
  is_usable:    boolean;        // false once the WO is finished/cancelled
  created_at:   string;
  upload_count: number;
  last_used_at: string | null;
}

export interface VehiclePhotoFolder extends WoPhotoSummary {
  date:            string;
  mechanic_name:   string;
  photo_count:     number;
  counts:          StageCounts;
  last_photo_at:   string | null;
  cover_thumb_url: string | null;
}

export const workOrderPhotosApi = {
  async list(workOrderId: string): Promise<WoPhotoList> {
    const { data } = await api.get(`/api/work-orders/${workOrderId}/photos/`);
    return data;
  },
  async upload(
    workOrderId: string, file: File, stage: PhotoStage, caption = "",
    onProgress?: (fraction: number) => void,
  ): Promise<WoPhoto> {
    const form = new FormData();
    form.append("image", file);
    form.append("stage", stage);
    if (caption) form.append("caption", caption);
    const { data } = await api.post(`/api/work-orders/${workOrderId}/photos/`, form, {
      onUploadProgress: (e: { loaded: number; total?: number }) => {
        if (onProgress && e.total) onProgress(Math.min(1, e.loaded / e.total));
      },
    });
    return data.photo;
  },
  async update(photoId: string, payload: { stage?: PhotoStage; caption?: string }): Promise<WoPhoto> {
    const { data } = await api.patch(`/api/work-order-photos/${photoId}/`, payload);
    return data.photo;
  },
  async remove(photoId: string): Promise<void> {
    await api.delete(`/api/work-order-photos/${photoId}/`);
  },
  async getLink(workOrderId: string): Promise<WoPhotoLink | null> {
    const { data } = await api.get(`/api/work-orders/${workOrderId}/photo-link/`);
    return data.link;
  },
  /** Returns the current QR link, making one if there is none (or a new one if regenerate). */
  async ensureLink(workOrderId: string, regenerate = false): Promise<WoPhotoLink> {
    const { data } = await api.post(`/api/work-orders/${workOrderId}/photo-link/`, { regenerate });
    return data.link;
  },
  async downloadZip(workOrderId: string): Promise<{ blob: Blob; filename: string }> {
    const res = await api.get(`/api/work-orders/${workOrderId}/photos/zip/`, { responseType: "blob" });
    const disposition = String(res.headers?.["content-disposition"] ?? "");
    const match = /filename="([^"]+)"/.exec(disposition);
    return { blob: res.data as Blob, filename: match?.[1] ?? "foto.zip" };
  },
  async vehicleFolders(vehicleId: string): Promise<VehiclePhotoFolder[]> {
    const { data } = await api.get(`/api/vehicles/${vehicleId}/photo-folders/`);
    return data.folders;
  },
};

/** Save a Blob as a file (zip download). */
export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** Best message from an axios error. */
export function photoApiMessage(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { message?: string } } })?.response?.data;
  return data?.message || fallback;
}
