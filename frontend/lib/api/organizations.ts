// =============================================================================
// === frontend/lib/api/organizations.ts ===
// =============================================================================
import api from "@/lib/api";

export interface Organization {
  id:           string;
  name:         string;
  // Added 5 Aug — the backend serializer now includes this too
  // (previously silently omitted from GET /api/organizations/mine/,
  // a real gap for any settings page needing to display the current
  // value). Auto-generated from the shop's own name at creation time
  // — see Organization._generate_invoice_code() on the backend —
  // customizable any time via organizationsApi.update() below.
  invoice_code: string;
  // 29 Aug 2026 — real onboarding gate. phone/address stay editable
  // later via update() below, same as invoice_code already is.
  // onboarding_completed is read-only — it only ever flips via
  // completeOnboarding() below, never a generic settings edit.
  phone:        string;
  address:      string;
  onboarding_completed: boolean;
// 9 Sep 2026 — Phase 18, Task 18.6. Real, owner-configurable
  // business-rule flag — same "editable in Settings" treatment
  // already given to phone/address/invoice_code below. default=True
  // on the backend; see Organization.requires_sequential_period_
  // closing's own docstring (backend models.py) for why this is a
  // deliberate LOOSENING of an existing guard (AccountingPeriod.
  // close()'s own strict sequential-order check), not a toggle on
  // something previously unconstrained.
  requires_sequential_period_closing: boolean;
  plan:         string;
  is_active:    boolean;
  created_at:   string;
  // 6 Oct 2026 — Organization Logo. Read-only here (output) — the
  // real write path is uploadLogo()/deleteLogo() below, a dedicated
  // multipart endpoint, never this interface's own update(). Relative
  // /media/ URL string, same shape as SupplierInvoice's own
  // `attachment` field already is — null when no logo has been
  // uploaded yet.
  logo:         string | null;
  // 12 Dec 2026 — Pengaturan -> Peringatan Stok: the number for each
  // stock-alert tier, as decimal strings ("2.00"). Owner-editable via
  // update() below.
  stock_alert_mahal:       string;
  stock_alert_sedang:      string;
  stock_alert_cepat_habis: string;
}

export const organizationsApi = {
  async mine(): Promise<{ organization: Organization; role: string } | null> {
    try {
      const { data } = await api.get("/api/organizations/mine/");
      return { organization: data.organization, role: data.role };
    } catch {
      return null;
    }
  },
  // Added 5 Aug — Organization Settings (/settings/organization).
  // Owner-only on the backend (a real 403 for anyone else) — this
  // client function doesn't re-check that itself, matching how every
  // other write-endpoint client in this app stays a thin wrapper and
  // leaves real enforcement to the server.
  // phone/address added 29 Aug 2026 — same "everything gathered at
  // onboarding stays editable in Settings afterward" philosophy
  // already established for invoice_code.
  //
  // 3 Sep 2026 — this is now ALSO the real save path for onboarding's
  // own Step 1 (see OnboardingOverlay.tsx) — completeOnboarding()
  // below no longer saves these fields itself.
  async update(payload: {
    name?: string; invoice_code?: string; phone?: string; address?: string;
    requires_sequential_period_closing?: boolean;
    stock_alert_mahal?: string; stock_alert_sedang?: string; stock_alert_cepat_habis?: string;
  }): Promise<Organization> {
    const { data } = await api.patch("/api/organizations/mine/", payload);
    return data.organization;
  },

  // 29 Aug 2026 — the real, single action behind the mandatory
  // first-login welcome gate.
  //
  // 3 Sep 2026 — REDESIGNED to take NO payload, matching the
  // backend's own redesign for the Opening Balance wizard becoming a
  // genuine mandatory Step 2: this used to save phone/address/
  // invoice_code AND flip the flag in one call, which left nothing
  // persisted for a mid-Step-2 refresh to resume from. Step 1 now
  // saves via update() above; this call's only remaining job is the
  // final flag flip. Called identically from both of Step 2's real
  // exit paths (a posted OpeningBalanceSession, or "Bengkel Baru").
  async completeOnboarding(): Promise<Organization> {
    const { data } = await api.post("/api/organizations/mine/complete-onboarding/");
    return data.organization;
  },

  // 6 Oct 2026 — Organization Logo. Same FormData-multipart pattern
  // already proven by purchasingApi.uploadAttachment() — a real file
  // doesn't mix with a JSON body, so this is its own dedicated call,
  // not a field on update() above.
  async uploadLogo(file: File): Promise<Organization> {
    const formData = new FormData();
    formData.append("logo", file);
    const { data } = await api.post("/api/organizations/mine/logo/", formData);
    return data.organization;
  },

  async deleteLogo(): Promise<Organization> {
    const { data } = await api.delete("/api/organizations/mine/logo/");
    return data.organization;
  },
};
