"use client";
// =============================================================================
// === frontend/components/layout/NewVersionBar.tsx ===
// =============================================================================
// 28 Dec 2026 — shown when a newer Arthasee is live than the one this page
// runs (lib/appVersion.ts). It floats, so nothing on the page moves under
// someone's finger, and only a click reloads: unsaved typing is theirs to save.
import { useNewVersion } from "@/lib/appVersion";
import { RefreshCw } from "lucide-react";

export default function NewVersionBar() {
  const { available, later } = useNewVersion();
  return (
    // Always in the page, so screen readers announce the text when it appears.
    <div className="newver-place" role="status">
      {available && (
        <div className="newver">
          <div className="newver-text">
            <strong>Versi baru Arthasee tersedia.</strong> Simpan dulu pekerjaan Anda, lalu muat ulang.
          </div>
          <div className="newver-actions">
            <button type="button" className="btn-ghost" onClick={later}>Nanti</button>
            <button type="button" className="btn-rust" onClick={() => window.location.reload()}>
              <RefreshCw size={15} /> Muat ulang
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
