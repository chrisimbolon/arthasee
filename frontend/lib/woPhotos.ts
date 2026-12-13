// =============================================================================
// === frontend/lib/woPhotos.ts ===
// =============================================================================
// 13 Dec 2026 — Work Order photos: shared types and small pure helpers
// (no React, no fetching), used by the owner pages, the mechanic page
// and the QR upload page.

export type PhotoStage = "BEFORE" | "FINDING" | "AFTER";

export const PHOTO_STAGES: { key: PhotoStage; label: string; hint: string }[] = [
  { key: "BEFORE",  label: "Sebelum", hint: "Kondisi saat masuk: 4 sisi, odometer, lecet." },
  { key: "FINDING", label: "Temuan",  hint: "Kerusakan yang ditemukan saat dibongkar." },
  { key: "AFTER",   label: "Sesudah", hint: "Hasil kerja: part baru terpasang, odometer keluar." },
];

export function stageLabel(stage: string): string {
  return PHOTO_STAGES.find((s) => s.key === stage)?.label ?? stage;
}

/** Badge + placeholder colours per stage (Arthasee tokens). */
export function stageTone(stage: string): { bg: string; ink: string; tile: string } {
  switch (stage) {
    case "FINDING": return { bg: "var(--hazard-light)", ink: "var(--hazard-ink)", tile: "#EEDCB8" };
    case "AFTER":   return { bg: "var(--workshop-lt)",  ink: "var(--workshop)",   tile: "#CFDDCF" };
    default:        return { bg: "#E3E6E8",             ink: "#3E4850",           tile: "#D5DADE" };
  }
}

export interface WoPhoto {
  id:                string;
  work_order:        string;
  work_order_number: string;
  stage:             PhotoStage;
  stage_label:       string;
  caption:           string;
  width:             number;
  height:            number;
  size_bytes:        number;
  source:            "OWNER" | "MECHANIC" | "QR";
  taken_by:          string;
  created_at:        string;
  thumb_url:         string;
  full_url:          string;
  download_url?:     string;   // owner only
  can_delete?:       boolean;  // mechanic login: own photo, < 10 minutes
  delete_key?:       string;   // QR upload: undo key, < 10 minutes
}

export type StageCounts = Record<PhotoStage, number>;

export interface WoPhotoSummary {
  id:            string;
  number:        string;
  status:        string;
  status_label:  string;
  plate_number:  string;
  vehicle_model: string;
}

export function emptyCounts(): StageCounts {
  return { BEFORE: 0, FINDING: 0, AFTER: 0 };
}

export function countByStage(photos: { stage: string }[]): StageCounts {
  const counts = emptyCounts();
  for (const p of photos) if (p.stage in counts) counts[p.stage as PhotoStage] += 1;
  return counts;
}

/** Photos grouped in stage order; empty stages included only if asked. */
export function groupByStage<T extends { stage: string }>(photos: T[], includeEmpty = false) {
  return PHOTO_STAGES
    .map((s) => ({ ...s, photos: photos.filter((p) => p.stage === s.key) }))
    .filter((g) => includeEmpty || g.photos.length > 0);
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
}

/** "10.14" (local time) for photo captions. */
export function timeLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${String(d.getHours()).padStart(2, "0")}.${String(d.getMinutes()).padStart(2, "0")}`;
}

/** Photo file URLs come back relative ("/api/work-order-photos/..."). */
export function photoSrc(path: string, apiBase: string): string {
  if (/^https?:\/\//.test(path)) return path;
  return `${apiBase.replace(/\/+$/, "")}${path}`;
}

/** Fit (w, h) inside a box of maxEdge, never enlarging. */
export function fitWithin(w: number, h: number, maxEdge: number): { w: number; h: number } {
  const longest = Math.max(w, h);
  if (longest <= maxEdge || longest <= 0) return { w, h };
  const scale = maxEdge / longest;
  return { w: Math.max(1, Math.round(w * scale)), h: Math.max(1, Math.round(h * scale)) };
}

/** SVG path for a QR module matrix ("0"/"1" rows), 1 unit per module. */
export function qrPath(rows: string[], offset = 0): string {
  const parts: string[] = [];
  rows.forEach((row, r) => {
    let c = 0;
    while (c < row.length) {
      if (row[c] === "1") {
        let end = c;
        while (end < row.length && row[end] === "1") end++;
        parts.push(`M${c + offset} ${r + offset}h${end - c}v1h-${end - c}z`);
        c = end;
      } else {
        c++;
      }
    }
  });
  return parts.join("");
}
