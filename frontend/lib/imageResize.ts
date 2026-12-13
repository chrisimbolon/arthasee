// =============================================================================
// === frontend/lib/imageResize.ts ===
// =============================================================================
// 13 Dec 2026 — shrink a phone photo BEFORE it leaves the phone: a 4–8 MB
// camera JPEG becomes a ~300 KB JPEG, longest side 1600 px. Saves the
// mechanic's data quota and makes uploads quick on a weak signal. The
// server re-encodes to WebP anyway (backend photo_images.py) — this
// step is about the upload, not the final quality.
//
// Never blocks an upload: if the browser can't decode the file
// (e.g. HEIC on Android Chrome), the original is sent and the server
// gives a clear message if it can't read it either.
import { fitWithin } from "./woPhotos";

export const UPLOAD_MAX_EDGE = 1600;
const JPEG_QUALITY = 0.85;
const KEEP_ORIGINAL_BELOW_BYTES = 1.5 * 1024 * 1024;

export async function prepareForUpload(file: File): Promise<File> {
  if (typeof window === "undefined" || typeof createImageBitmap !== "function") return file;
  let bitmap: ImageBitmap;
  try {
    // "from-image" = apply the EXIF rotation, so the photo is upright.
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" } as ImageBitmapOptions);
  } catch {
    return file;
  }
  try {
    const { w, h } = fitWithin(bitmap.width, bitmap.height, UPLOAD_MAX_EDGE);
    const alreadySmall = w === bitmap.width && h === bitmap.height
      && file.type === "image/jpeg" && file.size <= KEEP_ORIGINAL_BELOW_BYTES;
    if (alreadySmall) return file;

    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.fillStyle = "#ffffff";               // transparent PNG -> white, not black
    ctx.fillRect(0, 0, w, h);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, w, h);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
    if (!blob || blob.size === 0 || blob.size >= file.size) return file;
    const base = (file.name || "foto").replace(/\.[^.]+$/, "");
    return new File([blob], `${base}.jpg`, { type: "image/jpeg", lastModified: Date.now() });
  } catch {
    return file;
  } finally {
    bitmap.close();
  }
}
