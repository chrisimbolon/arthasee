"use client";
// =============================================================================
// === frontend/components/mechanics/MechanicLoginModal.tsx ===
// =============================================================================
// 13 Dec 2026 — owner turns a mechanic's phone + PIN login on, or changes
// its phone/email (same form, pre-filled). The PIN is made by the system
// and emailed to the mechanic; the owner never sees it. If the email
// didn't go out, the owner is told so (and can press "Kirim ulang PIN").
import { Mechanic, MechanicPinResult, mechanicsApi } from "@/lib/api/workorders";
import { normalizeLoginPhone, PHONE_INVALID_MESSAGE } from "@/lib/mechanicPhone";
import axios from "axios";
import { Loader2, X } from "lucide-react";
import { useState } from "react";

export function mechanicLoginApiMessage(err: unknown, fallback: string): string {
  if (axios.isAxiosError(err)) {
    const data = (err as { response?: { data?: unknown } }).response?.data as
      { message?: string; errors?: Record<string, string[]> } | undefined;
    if (data?.message) return data.message;
    if (data?.errors?.email) return "Alamat email tidak valid.";
    if (data?.errors?.phone) return PHONE_INVALID_MESSAGE;
  }
  return fallback;
}

export default function MechanicLoginModal({
  mechanic, onClose, onDone,
}: {
  mechanic: Mechanic;
  onClose: () => void;
  onDone: (result: MechanicPinResult) => void;
}) {
  const existing = mechanic.login;
  const isChange = !!existing?.is_active;
  const [phone, setPhone] = useState(existing?.phone_display ?? "");
  const [email, setEmail] = useState(existing?.email ?? "");
  const [phoneError, setPhoneError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!normalizeLoginPhone(phone)) { setPhoneError(PHONE_INVALID_MESSAGE); return; }
    setPhoneError(null);
    setSaving(true);
    try {
      onDone(await mechanicsApi.activateLogin(mechanic.id, phone.trim(), email.trim()));
    } catch (err) {
      setError(mechanicLoginApiMessage(err, "Gagal mengaktifkan login. Coba lagi."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div role="dialog" aria-modal="true" aria-label={`Akun login untuk ${mechanic.name}`}
      style={{ position: "fixed", inset: 0, background: "rgba(23,24,26,0.5)", display: "flex", alignItems: "center", justifyContent: "center", zIndex: 100, padding: 16 }}>
      <div className="card" style={{ width: 440, maxWidth: "100%", background: "var(--paper-3)" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>Akun login untuk {mechanic.name}</h2>
          <button type="button" onClick={onClose} aria-label="Tutup" style={{ background: "none", border: "none", display: "flex", cursor: "pointer" }}><X size={18} /></button>
        </div>
        <p style={{ fontSize: 13.5, color: "var(--steel)", lineHeight: 1.5, marginBottom: 16 }}>
          {mechanic.name} masuk di HP-nya sendiri dengan No. HP + PIN 6 angka. PIN dibuat acak oleh sistem dan dikirim ke email mekanik.
          {isChange && " Menyimpan perubahan ini mengirim PIN BARU — PIN lama langsung tidak berlaku."}
        </p>

        <form onSubmit={submit} noValidate>
          <div style={{ marginBottom: 14 }}>
            <label className="label" htmlFor="ml-phone">No. HP untuk login</label>
            <input id="ml-phone" className="input mono" type="tel" inputMode="tel" autoFocus
              value={phone} onChange={(e) => { setPhone(e.target.value); setPhoneError(null); }}
              onBlur={() => { if (phone.trim() && !normalizeLoginPhone(phone)) setPhoneError(PHONE_INVALID_MESSAGE); }}
              placeholder="0812 3456 7890" style={{ width: "100%" }}
              aria-invalid={!!phoneError} aria-describedby={phoneError ? "ml-phone-err" : undefined} />
            {phoneError && <div id="ml-phone-err" style={{ color: "var(--danger)", fontSize: 12.5, marginTop: 5 }}>{phoneError}</div>}
          </div>
          <div style={{ marginBottom: 14 }}>
            <label className="label" htmlFor="ml-email">Email mekanik (tujuan PIN)</label>
            <input id="ml-email" className="input" type="email" required
              value={email} onChange={(e) => setEmail(e.target.value)} placeholder="nama@gmail.com" style={{ width: "100%" }} />
            <div style={{ fontSize: 12, color: "var(--steel)", marginTop: 5 }}>Disimpan untuk &ldquo;Kirim ulang PIN&rdquo; nanti.</div>
          </div>

          <div style={{ background: "var(--workshop-lt)", color: "var(--workshop)", borderRadius: 8, padding: "10px 12px", fontSize: 13, lineHeight: 1.5, marginBottom: 16 }}>
            PIN tidak ditampilkan ke pemilik. Kalau mekanik lupa, tekan Reset PIN — PIN baru dikirim ke email yang sama dan PIN lama langsung mati.
          </div>

          {error && (
            <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "9px 12px", borderRadius: 6, fontSize: 13, marginBottom: 14 }}>
              {error}
            </div>
          )}

          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button type="button" className="btn-ghost" onClick={onClose} style={{ flex: "1 1 auto", justifyContent: "center" }}>Batal</button>
            <button type="submit" className="btn-rust" disabled={saving || !phone.trim() || !email.trim()} style={{ flex: "2 1 auto", justifyContent: "center" }}>
              {saving ? <Loader2 size={15} style={{ animation: "spin 1s linear infinite" }} /> : (isChange ? "Simpan & kirim PIN baru" : "Aktifkan login & kirim PIN")}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
