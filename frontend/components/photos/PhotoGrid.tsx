"use client";
// =============================================================================
// === frontend/components/photos/PhotoGrid.tsx ===
// =============================================================================
// 13 Dec 2026 — photos grouped Sebelum / Temuan / Sesudah, thumbnails
// only (~20 KB each, lazy-loaded). Clicking one opens the lightbox at
// its position in the same stage order.
import { groupByStage, photoSrc, stageTone, timeLabel, WoPhoto } from "@/lib/woPhotos";

export function orderedPhotos(photos: WoPhoto[]): WoPhoto[] {
  return groupByStage(photos).flatMap((g) => g.photos);
}

export default function PhotoGrid({
  photos, apiBase, onOpen, minTile = 150, emptyText = "Belum ada foto.",
}: {
  photos: WoPhoto[];
  apiBase: string;
  onOpen: (photoId: string) => void;
  minTile?: number;
  emptyText?: string;
}) {
  const groups = groupByStage(photos);
  if (groups.length === 0) {
    return <p style={{ fontSize: 13.5, color: "var(--steel)", padding: "12px 0" }}>{emptyText}</p>;
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
      {groups.map((group) => {
        const tone = stageTone(group.key);
        return (
          <section key={group.key} aria-label={`Foto ${group.label}`} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <span style={{ fontSize: 11, fontWeight: 600, letterSpacing: 0.6, textTransform: "uppercase", padding: "3px 8px", borderRadius: 999, background: tone.bg, color: tone.ink }}>
                {group.label}
              </span>
              <span style={{ fontSize: 12.5, color: "var(--steel)" }}>{group.photos.length} foto · {group.hint}</span>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: `repeat(auto-fill, minmax(${minTile}px, 1fr))`, gap: 12 }}>
              {group.photos.map((p) => (
                <figure key={p.id} style={{ margin: 0, display: "flex", flexDirection: "column", gap: 5, minWidth: 0 }}>
                  <button
                    type="button" onClick={() => onOpen(p.id)}
                    aria-label={`Buka foto ${group.label}${p.caption ? `: ${p.caption}` : ""}`}
                    style={{ padding: 0, border: 0, borderRadius: 8, overflow: "hidden", background: tone.tile, aspectRatio: "4 / 3", cursor: "zoom-in", display: "block", width: "100%" }}
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={photoSrc(p.thumb_url, apiBase)} alt={p.caption || `Foto ${group.label}`}
                      loading="lazy" decoding="async"
                      style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
                    />
                  </button>
                  <figcaption style={{ fontSize: 12, lineHeight: 1.4, color: "var(--steel)", overflow: "hidden" }}>
                    {p.caption && <span style={{ color: "var(--ink)", display: "block", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{p.caption}</span>}
                    <span className="mono">{timeLabel(p.created_at)}{p.taken_by ? ` · ${p.taken_by}` : ""}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}
