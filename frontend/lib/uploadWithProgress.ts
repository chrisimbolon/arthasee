// =============================================================================
// === frontend/lib/uploadWithProgress.ts ===
// =============================================================================
// 13 Dec 2026 — POST a multipart form and report upload progress (fetch
// can't report upload progress; XMLHttpRequest can). Used by the
// mechanic and QR upload pages, which don't use the owner axios client.

export class UploadError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function uploadWithProgress<T>(
  url: string,
  form: FormData,
  { headers = {}, onProgress }: { headers?: Record<string, string>; onProgress?: (fraction: number) => void } = {},
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    Object.entries(headers).forEach(([k, v]) => xhr.setRequestHeader(k, v));
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.min(1, e.loaded / e.total));
    };
    xhr.onload = () => {
      let data: unknown = null;
      try { data = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(data as T);
      } else {
        const message = (data as { message?: string; detail?: string } | null)?.message
          ?? (data as { detail?: string } | null)?.detail
          ?? (xhr.status === 413 ? "Foto terlalu besar." : "Gagal mengirim foto. Coba lagi.");
        reject(new UploadError(String(message), xhr.status));
      }
    };
    xhr.onerror = () => reject(new UploadError("Tidak ada koneksi. Foto belum terkirim — coba lagi.", 0));
    xhr.ontimeout = () => reject(new UploadError("Koneksi terlalu lambat. Coba lagi.", 0));
    xhr.timeout = 120000;
    xhr.send(form);
  });
}
