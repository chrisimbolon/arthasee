// =============================================================================
// === frontend/app/mekanik/layout.tsx ===
// =============================================================================
// 28 Dec 2026 — the mechanics' pages stay open on their phones too.
import NewVersionBar from "@/components/layout/NewVersionBar";

export default function MekanikLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children}
      <NewVersionBar />
    </>
  );
}
