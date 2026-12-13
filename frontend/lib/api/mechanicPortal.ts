// =============================================================================
// === frontend/lib/api/mechanicPortal.ts ===
// =============================================================================
// 13 Dec 2026 — the mechanic's own login (No. HP + PIN) and dashboard.
// A completely separate client from lib/api.ts, exactly like
// lib/api/customerAuth.ts and for the same reason: an owner token and a
// mechanic token must never ride on the same axios instance. The backend
// refuses a mechanic token on every owner endpoint anyway — this keeps
// the frontend from even trying.
//
// "Tetap masuk di HP ini" ON  -> token in localStorage (30-day token)
//                         OFF -> token in sessionStorage (12-hour token,
//                                gone when the browser closes)

import { UploadError, uploadWithProgress } from "../uploadWithProgress";
import type { PhotoStage, StageCounts, WoPhoto, WoPhotoSummary } from "../woPhotos";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const STORAGE_KEY = "arthasee_mechanic_access_token";
const LAST_PHONE_KEY = "arthasee_mechanic_last_phone";

function safe<T>(fn: () => T, fallback: T): T {
  try { return fn(); } catch { return fallback; }
}

export const mechanicTokenStorage = {
  get(): string | null {
    if (typeof window === "undefined") return null;
    return safe(() => window.localStorage.getItem(STORAGE_KEY), null)
      ?? safe(() => window.sessionStorage.getItem(STORAGE_KEY), null);
  },
  set(token: string, remember: boolean) {
    if (typeof window === "undefined") return;
    this.clear();
    const store = remember ? window.localStorage : window.sessionStorage;
    safe(() => store.setItem(STORAGE_KEY, token), undefined);
  },
  /** Replace the token where it already lives (after a PIN change). */
  replace(token: string) {
    if (typeof window === "undefined") return;
    const inLocal = safe(() => window.localStorage.getItem(STORAGE_KEY) !== null, false);
    this.set(token, inLocal);
  },
  clear() {
    if (typeof window === "undefined") return;
    safe(() => window.localStorage.removeItem(STORAGE_KEY), undefined);
    safe(() => window.sessionStorage.removeItem(STORAGE_KEY), undefined);
  },
  /** Last phone used on this device, to pre-fill the login form. */
  lastPhone(): string {
    if (typeof window === "undefined") return "";
    return safe(() => window.localStorage.getItem(LAST_PHONE_KEY) ?? "", "");
  },
  rememberPhone(phone: string) {
    if (typeof window === "undefined") return;
    safe(() => window.localStorage.setItem(LAST_PHONE_KEY, phone), undefined);
  },
};

export class MechanicApiError extends Error {
  status: number;
  retryAfterSeconds?: number;
  constructor(message: string, status: number, retryAfterSeconds?: number) {
    super(message);
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

async function mechanicFetch<T>(path: string, options: RequestInit = {}, withToken = true): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  const token = withToken ? mechanicTokenStorage.get() : null;
  if (token) headers.Authorization = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...options, headers });
  } catch {
    throw new MechanicApiError("Tidak ada koneksi. Periksa internet HP Anda lalu coba lagi.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && withToken) mechanicTokenStorage.clear();
    const message = (data && (data.message || data.detail)) || "Terjadi kesalahan. Coba lagi.";
    throw new MechanicApiError(String(message), res.status, data?.retry_after_seconds);
  }
  return data as T;
}

export interface MechanicSession {
  access:            string;
  expires_at:        string;
  mechanic_name:     string;
  organization_name: string;
}

export interface MechanicJob {
  id:              string;
  number:          string;
  status:          "OPEN" | "IN_PROGRESS" | "QC" | "DONE" | "CANCELLED";
  status_label:    string;
  plate_number:    string;
  vehicle_model:   string;
  is_responsible:  boolean;
  my_stages:       string[];
  work_started_at: string | null;
  created_at:      string;
  photo_count:     number;    // 13 Dec 2026 — Work Order photos
}

export interface MechanicWoPhotos {
  work_order:  WoPhotoSummary;
  photos:      WoPhoto[];      // can_delete set on each
  counts:      StageCounts;
  total_bytes: number;
  limit:       number;
  can_upload:  boolean;
  mechanic:    { id: string; name: string };
}

export interface MechanicDashboard {
  mechanic:     { id: string; name: string };
  organization: { name: string };
  login:        { phone: string };
  target: {
    year:              number;
    month:             number;
    days_left:         number;
    // Decimals arrive as JSON numbers from this endpoint (raw Decimal,
    // not a serializer field) — accept both to stay safe.
    monthly_target:    number | string;
    labor_revenue:     number | string;
    percent_of_target: number | string;
  };
  counts: { done_this_month: number; in_progress: number };
  jobs:   MechanicJob[];
}

export const mechanicPortalApi = {
  async login(phone: string, pin: string, remember: boolean): Promise<MechanicSession> {
    const data = await mechanicFetch<{ session: MechanicSession }>(
      "/api/mechanic-auth/login/",
      { method: "POST", body: JSON.stringify({ phone, pin, remember }) },
      false,
    );
    mechanicTokenStorage.set(data.session.access, remember);
    return data.session;
  },
  async me(): Promise<MechanicDashboard> {
    return mechanicFetch<MechanicDashboard>("/api/mechanic/me/");
  },
  async changePin(currentPin: string, newPin: string): Promise<string> {
    const data = await mechanicFetch<{ message: string; session: MechanicSession }>(
      "/api/mechanic/change-pin/",
      { method: "POST", body: JSON.stringify({ current_pin: currentPin, new_pin: newPin }) },
    );
    mechanicTokenStorage.replace(data.session.access);
    return data.message;
  },
  logout() {
    mechanicTokenStorage.clear();
  },
  // 13 Dec 2026 — photos for a Work Order assigned to this mechanic.
  async photos(workOrderId: string): Promise<MechanicWoPhotos> {
    return mechanicFetch<MechanicWoPhotos>(`/api/mechanic/work-orders/${workOrderId}/photos/`);
  },
  async uploadPhoto(
    workOrderId: string, file: File, stage: PhotoStage, caption: string,
    onProgress?: (fraction: number) => void,
  ): Promise<WoPhoto> {
    const form = new FormData();
    form.append("image", file);
    form.append("stage", stage);
    if (caption) form.append("caption", caption);
    const token = mechanicTokenStorage.get();
    try {
      const data = await uploadWithProgress<{ photo: WoPhoto }>(
        `${API_BASE}/api/mechanic/work-orders/${workOrderId}/photos/`, form,
        { headers: token ? { Authorization: `Bearer ${token}` } : {}, onProgress },
      );
      return data.photo;
    } catch (err) {
      if (err instanceof UploadError && err.status === 401) mechanicTokenStorage.clear();
      if (err instanceof UploadError) throw new MechanicApiError(err.message, err.status);
      throw err;
    }
  },
  async deletePhoto(photoId: string): Promise<void> {
    await mechanicFetch(`/api/mechanic/work-order-photos/${photoId}/`, { method: "DELETE" });
  },
};
