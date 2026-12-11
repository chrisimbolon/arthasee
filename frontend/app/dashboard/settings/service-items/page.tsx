"use client";
// =============================================================================
// === frontend/app/dashboard/settings/service-items/page.tsx ===
// =============================================================================
// 11 Dec 2026 — Daftar Jasa moved. Made looked for jasa on the Spare Parts page
// (to him both are what the shop sells), so Daftar Jasa is now the "Jasa" tab
// of Spare Parts & Jasa: /dashboard/inventory?tab=jasa, built by
// components/service/ServiceItemsPanel.tsx. This route stays only so old links
// and bookmarks still land in the right place.
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

const JASA_TAB = "/dashboard/inventory?tab=jasa";

export default function ServiceItemsMovedPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace(JASA_TAB);
  }, [router]);

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)", fontSize: 14 }}>
      <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} />
      Daftar Jasa sekarang ada di{" "}
      <Link href={JASA_TAB} style={{ color: "var(--rust)", fontWeight: 600 }}>Spare Parts &amp; Jasa → Jasa</Link>.
    </div>
  );
}
