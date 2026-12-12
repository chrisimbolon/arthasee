"use client";
// =============================================================================
// === frontend/app/dashboard/settings/stock-alerts/page.tsx ===
// =============================================================================
// 12 Dec 2026 — Pengaturan -> Peringatan Stok. The shop's number for each
// stock-alert tier (Organization.stock_alert_mahal / _sedang / _cepat_habis):
// a part in that tier shows under "Stok Perlu Diisi" on Ringkasan when its
// stock is at or below the number. Defaults are Made's own (0 / 2 / 5).
// "Atur sendiri" and "Tidak distok" have no shop-wide number and are shown
// read-only, with their part counts, so every part is accounted for.
// Owner-only to save (the backend returns 403 to anyone else), same as the
// other Pengaturan tabs.
import { Organization, organizationsApi } from "@/lib/api/organizations";
import { partsApi, StockAlertLevel, StockSummary } from "@/lib/api/service";
import SettingsSubNav from "@/components/settings/SettingsSubNav";
import {
  STOCK_ALERT_CHIP, STOCK_ALERT_EXAMPLES, STOCK_ALERT_LABELS, STOCK_ALERT_LEVELS, StockAlertTier,
} from "@/lib/stockAlerts";
import { AlertTriangle, Check, Loader2, Save } from "lucide-react";
import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";

type TierForm = Record<StockAlertTier, string>;

const FIELD: Record<StockAlertTier, "stock_alert_mahal" | "stock_alert_sedang" | "stock_alert_cepat_habis"> = {
  MAHAL: "stock_alert_mahal",
  SEDANG: "stock_alert_sedang",
  CEPAT_HABIS: "stock_alert_cepat_habis",
};

function isTier(level: StockAlertLevel): level is StockAlertTier {
  return level === "MAHAL" || level === "SEDANG" || level === "CEPAT_HABIS";
}

// "2.00" -> "2", "7.50" -> "7.5": what the owner typed, not the DB's padding.
function plain(value: string): string {
  const n = parseFloat(value);
  return Number.isFinite(n) ? String(n) : "";
}

function formFrom(org: Organization): TierForm {
  return {
    MAHAL: plain(org.stock_alert_mahal),
    SEDANG: plain(org.stock_alert_sedang),
    CEPAT_HABIS: plain(org.stock_alert_cepat_habis),
  };
}

// Same limits as the backend's DecimalField(10, 2) + MinValueValidator(0).
function validNumber(value: string): boolean {
  return /^\d{1,8}([.,]\d{1,2})?$/.test(value.trim());
}

export default function StockAlertSettingsPage() {
  const [org, setOrg] = useState<Organization | null>(null);
  const [form, setForm] = useState<TierForm>({ MAHAL: "0", SEDANG: "2", CEPAT_HABIS: "5" });
  const [summary, setSummary] = useState<StockSummary | null>(null);
  const [isOwner, setIsOwner] = useState(true);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    organizationsApi.mine().then((res) => {
      if (res) {
        setOrg(res.organization);
        setForm(formFrom(res.organization));
        setIsOwner(res.role === "owner");
      }
    }).finally(() => setLoading(false));
    // Counts are a nice-to-have: without them the table shows "—".
    partsApi.stockSummary().then(setSummary).catch(() => setSummary(null));
  }, []);

  const invalid = (Object.keys(form) as StockAlertTier[]).filter((t) => !validNumber(form[t]));

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (invalid.length > 0) {
      setError("Isi setiap batas dengan angka 0 atau lebih (maksimal 2 angka di belakang koma).");
      return;
    }
    setSaving(true); setError(null); setSaved(false);
    try {
      const toApi = (v: string) => v.trim().replace(",", ".");
      const updated = await organizationsApi.update({
        stock_alert_mahal: toApi(form.MAHAL),
        stock_alert_sedang: toApi(form.SEDANG),
        stock_alert_cepat_habis: toApi(form.CEPAT_HABIS),
      });
      setOrg(updated);
      setForm(formFrom(updated));
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    } catch (err) {
      const data = (err as { response?: { data?: { message?: string } } })?.response?.data;
      setError(data?.message || "Gagal menyimpan pengaturan.");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--steel)" }}><Loader2 size={16} style={{ animation: "spin 1s linear infinite" }} /> Memuat…</div>;
  }

  if (!org) {
    return <div style={{ color: "var(--danger)" }}>Anda belum tergabung dalam bengkel manapun.</div>;
  }

  const count = (level: StockAlertLevel) =>
    summary ? String(summary.alert_level_counts?.[level] ?? 0) : "—";

  return (
    <div style={{ maxWidth: 860 }}>
      <SettingsSubNav />
      <h1 className="display" style={{ fontSize: 26, marginBottom: 4, textTransform: "none" }}>Peringatan Stok</h1>
      <p style={{ color: "var(--steel)", fontSize: 14, marginBottom: 24, maxWidth: 680 }}>
        Part muncul di kartu <strong>Stok Perlu Diisi</strong> pada Ringkasan saat stoknya sama dengan
        atau di bawah batas tingkatnya. Tingkat tiap part dipilih di formulir part
        (<Link href="/dashboard/inventory" style={{ color: "var(--rust)" }}>Spare Parts &amp; Jasa</Link>).
      </p>

      {!isOwner && (
        <div style={{ background: "var(--paper-3)", color: "var(--steel)", padding: "10px 14px", borderRadius: 6, fontSize: 13, marginBottom: 16, display: "flex", alignItems: "center", gap: 8 }}>
          <AlertTriangle size={15} /> Hanya pemilik bengkel yang bisa mengubah pengaturan ini.
        </div>
      )}

      {error && (
        <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "10px 14px", borderRadius: 5, fontSize: 13, marginBottom: 16 }}>
          {error}
        </div>
      )}

      <form onSubmit={handleSave} className="card" style={{ padding: 0 }}>
        <div style={{ overflowX: "auto" }}>
          <table className="data-table" style={{ minWidth: 600 }}>
            <thead>
              <tr>
                <th scope="col" style={{ width: "22%" }}>Tingkat</th>
                <th scope="col" style={{ width: "36%" }}>Contoh part</th>
                <th scope="col" style={{ width: "24%", textAlign: "right" }}>Peringatan saat stok ≤</th>
                <th scope="col" style={{ width: "18%", textAlign: "right" }}>Jumlah part</th>
              </tr>
            </thead>
            <tbody>
              {STOCK_ALERT_LEVELS.map((level) => (
                <tr key={level}>
                  <td>
                    <span style={{
                      ...STOCK_ALERT_CHIP[level], borderRadius: 99, padding: "3px 10px", fontSize: 12.5, fontWeight: 600,
                      border: level === "NOT_STOCKED" ? "1px solid var(--line)" : undefined,
                    }}>
                      {STOCK_ALERT_LABELS[level]}
                    </span>
                  </td>
                  <td style={{ color: isTier(level) ? "var(--ink-soft)" : "var(--steel)", fontSize: 13.5 }}>{STOCK_ALERT_EXAMPLES[level]}</td>
                  <td style={{ textAlign: "right" }}>
                    {isTier(level) ? (
                      <input
                        className="input mono" inputMode="decimal" aria-label={`Batas ${STOCK_ALERT_LABELS[level]}`}
                        value={form[level]} disabled={!isOwner || saving}
                        aria-invalid={invalid.includes(level) || undefined}
                        onChange={(e) => setForm({ ...form, [level]: e.target.value })}
                        style={{
                          width: 96, textAlign: "right",
                          borderColor: invalid.includes(level) ? "var(--danger)" : undefined,
                        }}
                      />
                    ) : (
                      <span style={{ fontSize: 13, color: "var(--steel)" }}>
                        {level === "CUSTOM" ? "per part" : "tidak ada"}
                      </span>
                    )}
                  </td>
                  <td className="mono" style={{ textAlign: "right" }}>{count(level)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 16, flexWrap: "wrap", padding: "14px 16px", borderTop: "1px solid var(--line)" }}>
          <p style={{ fontSize: 12.5, color: "var(--steel)", maxWidth: 560 }}>
            0 berarti &ldquo;saat stok habis&rdquo;. Part lama yang sudah punya Stok Min ada di{" "}
            <strong>Atur sendiri</strong> dengan angka yang sama; pindahkan ke tingkat lain dari formulir part kapan saja.
          </p>
          <button className="btn-rust" type="submit" disabled={saving || !isOwner} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : saved ? <Check size={15} /> : <Save size={15} />}
            {saved ? "Tersimpan" : "Simpan"}
          </button>
        </div>
      </form>
    </div>
  );
}
