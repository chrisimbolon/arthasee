"use client";
// =============================================================================
// === frontend/app/dashboard/vehicles/page.tsx ===
// =============================================================================
// 12 Dec 2026 — Kendaraan moved. Pelanggan and Kendaraan are one page now,
// "Pelanggan & Kendaraan" (/dashboard/customers): each customer with their
// cars under them, and the old Harus Servis / STNK Segera Habis filters as
// chips there. This route stays only so old links and bookmarks still land
// in the right place; ?filter= is passed on (due, stnk).
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

const TARGET = "/dashboard/customers";

export default function VehiclesMovedPage() {
  const router = useRouter();

  useEffect(() => {
    // Read the query directly: no useSearchParams, so no Suspense needed.
    const filter = new URLSearchParams(window.location.search).get("filter");
    router.replace(filter === "due" || filter === "stnk" ? `${TARGET}?filter=${filter}` : TARGET);
  }, [router]);

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)", fontSize: 14 }}>
      <Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} />
      Kendaraan sekarang ada di{" "}
      <Link href={TARGET} style={{ color: "var(--rust)", fontWeight: 600 }}>Pelanggan &amp; Kendaraan</Link>.
    </div>
  );
}
