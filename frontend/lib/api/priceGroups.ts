// =============================================================================
// === frontend/lib/api/priceGroups.ts ===
// =============================================================================
// 27 Dec 2026 — Golongan Harga. The rules live in apps/service/pricing.py.
// Reguler is the base price and is not in this list: its id is null.
import api from "@/lib/api";
import type { CustomerType, Part } from "@/lib/api/service";
import { useEffect, useState } from "react";

export const REGULAR_NAME = "Reguler";

export interface PriceGroup {
  id:             string;
  name:           string;
  customer_type:  CustomerType;
  labor_percent:  number;   // -10 = jasa 10% cheaper
  is_active:      boolean;
  customer_count: number;
  in_use:         boolean;  // can't be deleted, only switched off
}

export interface PriceGroupSettings {
  show_on_estimate: boolean;
  can_edit:         boolean;  // owner
  groups:           PriceGroup[];
}

export interface PriceGroupInput {
  id?:           string;
  name:          string;
  customer_type: CustomerType;
  labor_percent: number;
  is_active:     boolean;
}

export const priceGroupsApi = {
  async get(): Promise<PriceGroupSettings> {
    const { data } = await api.get("/api/price-groups/");
    return data;
  },
  // The whole page at once: a group that is left out is deleted.
  async save(payload: { show_on_estimate: boolean; groups: PriceGroupInput[] }): Promise<PriceGroupSettings> {
    const { data } = await api.put("/api/price-groups/", payload);
    return data;
  },
};

/** The groups for a form. null while loading, or when it failed: the form then works without them. */
export function usePriceGroups(): PriceGroupSettings | null {
  const [settings, setSettings] = useState<PriceGroupSettings | null>(null);
  useEffect(() => {
    let live = true;
    priceGroupsApi.get().then((s) => { if (live) setSettings(s); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return settings;
}

/** What this part costs in a price group: its own price for it, otherwise Reguler. */
export function partPriceFor(part: Part, priceGroupId: string | null | undefined): string {
  return (priceGroupId && part.group_prices?.[priceGroupId]) || part.unit_price;
}
