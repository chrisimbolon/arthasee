"use client";
// =============================================================================
// === frontend/components/photos/QrCode.tsx ===
// =============================================================================
// 13 Dec 2026 — draws a QR code from the module rows the backend sends
// (apps/workorders/qr.py). Plain SVG, 4-module white quiet zone, crisp
// edges — prints sharp at any size.
import { qrPath } from "@/lib/woPhotos";

export default function QrCode({ rows, size = 168, label }: { rows: string[]; size?: number; label: string }) {
  const n = rows.length + 8;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${n} ${n}`} role="img" aria-label={label} shapeRendering="crispEdges">
      <rect width={n} height={n} fill="#FFFFFF" />
      <path d={qrPath(rows, 4)} fill="#17181A" />
    </svg>
  );
}
