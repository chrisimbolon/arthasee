// =============================================================================
// === frontend/components/layout/BrandMark.tsx ===
// =============================================================================
// 14 Dec 2026 — the Arthasee "A" alone, for the icon rail and the phone top
// bar. Cut out of the existing /Logo-teks-dark.png with CSS (no new image
// file): the mark sits in a 500 × 500 square at x 56, y 99 of the 2172 × 724
// artwork; the rest is clipped. The PNG is transparent, so it works on any
// background. If the logo artwork ever changes, re-measure these numbers.
const ART_W = 2172;
const ART_H = 724;
const BOX_X = 56;
const BOX_Y = 99;
const BOX = 500;

export default function BrandMark({ size = 32 }: { size?: number }) {
  const scale = size / BOX;
  return (
    <span
      role="img"
      aria-label="Arthasee"
      style={{ display: "inline-block", width: size, height: size, overflow: "hidden", position: "relative", flexShrink: 0 }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- static export, images are unoptimized anyway */}
      <img
        src="/Logo-teks-dark.png"
        alt=""
        aria-hidden="true"
        draggable={false}
        style={{
          position: "absolute",
          left: -BOX_X * scale,
          top: -BOX_Y * scale,
          width: ART_W * scale,
          height: ART_H * scale,
          maxWidth: "none",
        }}
      />
    </span>
  );
}
