// =============================================================================
// === frontend/lib/printQrCard.ts ===
// =============================================================================
// 13 Dec 2026 — prints the "upload foto" QR card for one Work Order in
// its own small window (half A5 / 80 mm receipt friendly), so nothing
// else on the page ends up on paper. Every text is HTML-escaped.
import { qrPath } from "./woPhotos";

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch] as string
  ));
}

export interface QrCardInput {
  shopName:     string;
  plate:        string;
  vehicleModel: string;
  woNumber:     string;
  rows:         string[];
}

export function qrCardHtml(card: QrCardInput): string {
  const n = card.rows.length + 8;
  const svg = `<svg viewBox="0 0 ${n} ${n}" width="62mm" height="62mm" shape-rendering="crispEdges" xmlns="http://www.w3.org/2000/svg">`
    + `<rect width="${n}" height="${n}" fill="#fff"/><path d="${qrPath(card.rows, 4)}" fill="#000"/></svg>`;
  return `<!doctype html><html lang="id"><head><meta charset="utf-8"><title>Kartu QR ${escapeHtml(card.plate)}</title>
<style>
  @page { size: auto; margin: 8mm; }
  body { margin: 0; font-family: Helvetica, Arial, sans-serif; color: #000; }
  .card { width: 72mm; margin: 0 auto; border: 1px dashed #999; border-radius: 4mm; padding: 5mm; text-align: center; }
  .shop { font-size: 9pt; letter-spacing: .08em; text-transform: uppercase; }
  .plate { font-family: "Courier New", monospace; font-size: 22pt; font-weight: 700; margin: 2mm 0 1mm; }
  .meta { font-size: 9pt; margin-bottom: 2mm; }
  .cta { font-size: 11pt; font-weight: 700; margin-top: 2mm; }
  .note { font-size: 8pt; margin-top: 1.5mm; }
</style></head><body><div class="card">
<div class="shop">${escapeHtml(card.shopName)} · Foto Work Order</div>
<div class="plate">${escapeHtml(card.plate)}</div>
<div class="meta">${escapeHtml(card.vehicleModel)} · WO #${escapeHtml(card.woNumber)}</div>
${svg}
<div class="cta">Scan dengan kamera HP untuk upload foto</div>
<div class="note">Berlaku sampai WO selesai. Jangan dibagikan ke luar bengkel.</div>
</div><script>window.onload=function(){window.focus();window.print();};</script></body></html>`;
}

/** Opens the card in a small window and starts printing. False if the popup was blocked. */
export function printQrCard(card: QrCardInput): boolean {
  const w = window.open("", "_blank", "width=480,height=640");
  if (!w) return false;
  w.document.open();
  w.document.write(qrCardHtml(card));
  w.document.close();
  return true;
}
