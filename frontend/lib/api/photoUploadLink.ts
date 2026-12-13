// =============================================================================
// === frontend/lib/api/photoUploadLink.ts ===
// =============================================================================
// 13 Dec 2026 — the QR card upload page (/foto?t=...). No login at all:
// the token in the URL is the only permission, so this client never
// sends any stored token (owner, mechanic or customer).
import { uploadWithProgress } from "../uploadWithProgress";
import type { PhotoStage, StageCounts, WoPhoto, WoPhotoSummary } from "../woPhotos";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export interface PhotoLinkInfo {
  organization: { name: string };
  work_order:   WoPhotoSummary;
  mechanics:    { id: string; name: string; assigned: boolean }[];
  counts:       StageCounts;
  photo_count:  number;
  limit:        number;
}

export class PhotoLinkError extends Error {
  status: number;
  constructor(message: string, status: number) { super(message); this.status = status; }
}

const tokenPath = (token: string) => `${API_BASE}/api/photo-upload/${encodeURIComponent(token)}`;

export const photoUploadLinkApi = {
  async info(token: string): Promise<PhotoLinkInfo> {
    let res: Response;
    try {
      res = await fetch(`${tokenPath(token)}/`);
    } catch {
      throw new PhotoLinkError("Tidak ada koneksi. Periksa internet HP lalu coba lagi.", 0);
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new PhotoLinkError(data?.message || "Kode QR tidak bisa dibuka.", res.status);
    return data as PhotoLinkInfo;
  },
  async upload(
    token: string, file: File, stage: PhotoStage, caption: string, mechanicId: string,
    onProgress?: (fraction: number) => void,
  ): Promise<WoPhoto> {
    const form = new FormData();
    form.append("image", file);
    form.append("stage", stage);
    form.append("mechanic", mechanicId);
    if (caption) form.append("caption", caption);
    const data = await uploadWithProgress<{ photo: WoPhoto }>(`${tokenPath(token)}/`, form, { onProgress });
    return data.photo;
  },
  async remove(token: string, photo: WoPhoto): Promise<void> {
    const res = await fetch(
      `${tokenPath(token)}/photos/${photo.id}/?k=${encodeURIComponent(photo.delete_key ?? "")}`,
      { method: "DELETE" },
    );
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      throw new PhotoLinkError(data?.message || "Gagal menghapus foto.", res.status);
    }
  },
};
