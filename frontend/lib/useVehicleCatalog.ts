"use client";
// =============================================================================
// === frontend/lib/useVehicleCatalog.ts ===
// =============================================================================
// 12 Dec 2026 — the Merek/Model list (GET /api/vehicle-catalog/) for vehicle
// forms. `reload` after "+ Model baru" so the new model is selectable.
import { vehicleCatalogApi, VehicleCatalog } from "@/lib/api/service";
import { useCallback, useEffect, useState } from "react";

export function useVehicleCatalog(): { catalog: VehicleCatalog | null; failed: boolean; reload: () => Promise<void> } {
  const [catalog, setCatalog] = useState<VehicleCatalog | null>(null);
  const [failed, setFailed] = useState(false);

  const reload = useCallback(async () => {
    try {
      setCatalog(await vehicleCatalogApi.get());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => { reload(); }, [reload]);
  return { catalog, failed, reload };
}
