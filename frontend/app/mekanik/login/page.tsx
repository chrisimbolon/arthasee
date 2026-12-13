"use client";
// =============================================================================
// === frontend/app/mekanik/login/page.tsx ===
// =============================================================================
// 13 Dec 2026 — mechanic login (No. HP + 6-digit PIN), on the mechanic's
// own phone. Its own route and its own token (lib/api/mechanicPortal.ts),
// never the owner /login — a mechanic is not a CustomUser. The PIN comes
// by email when the owner turns the login on (Mekanik page).
import { MechanicApiError, mechanicPortalApi, mechanicTokenStorage } from "@/lib/api/mechanicPortal";
import { normalizeLoginPhone, PHONE_INVALID_MESSAGE, pinInput } from "@/lib/mechanicPhone";
import { Loader2 } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

export default function MechanicLoginPage() {
  const router = useRouter();
  const [phone, setPhone] = useState("");
  const [pin, setPin] = useState("");
  const [remember, setRemember] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (mechanicTokenStorage.get()) { router.replace("/mekanik"); return; }
    setPhone(mechanicTokenStorage.lastPhone());
  }, [router]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!normalizeLoginPhone(phone)) { setError(PHONE_INVALID_MESSAGE); return; }
    if (pin.length !== 6) { setError("PIN harus 6 angka."); return; }
    setLoading(true);
    try {
      await mechanicPortalApi.login(phone.trim(), pin, remember);
      mechanicTokenStorage.rememberPhone(phone.trim());
      router.replace("/mekanik");
    } catch (err) {
      setPin("");
      setError(err instanceof MechanicApiError ? err.message : "Gagal masuk. Coba lagi.");
    } finally {
      setLoading(false);
    }
  };

  const fieldStyle: React.CSSProperties = { height: 52, fontSize: 18, width: "100%" };

  return (
    <div style={{ minHeight: "100vh", background: "var(--paper)", display: "flex", justifyContent: "center", padding: "56px 20px 32px" }}>
      <div style={{ width: "100%", maxWidth: 400, display: "flex", flexDirection: "column", gap: 24 }}>
        <Image src="/Logo-teks-dark.png" alt="Arthasee" width={150} height={40} priority />
        <div>
          <h1 style={{ fontSize: 26, fontWeight: 700, marginBottom: 6 }}>Masuk sebagai mekanik</h1>
          <p style={{ fontSize: 14, color: "var(--steel)", lineHeight: 1.5 }}>
            Akun dibuat oleh pemilik bengkel dan PIN dikirim ke email Anda. Lupa PIN? Minta pemilik bengkel menekan &ldquo;Reset PIN&rdquo;.
          </p>
        </div>

        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 16 }}>
          <div>
            <label className="label" htmlFor="mech-phone">Nomor HP</label>
            <input
              id="mech-phone" className="input mono" type="tel" inputMode="tel" autoComplete="tel"
              value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="0812 3456 7890"
              style={fieldStyle} required
            />
          </div>
          <div>
            <label className="label" htmlFor="mech-pin">PIN (6 angka)</label>
            <input
              id="mech-pin" className="input mono" type="password" inputMode="numeric" autoComplete="current-password"
              value={pin} onChange={(e) => setPin(pinInput(e.target.value))} placeholder="••••••"
              style={{ ...fieldStyle, fontSize: 22, letterSpacing: 6 }} maxLength={6} required
            />
          </div>
          <label style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 14, minHeight: 44, cursor: "pointer" }}>
            <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)}
              style={{ width: 20, height: 20, accentColor: "var(--workshop)" }} />
            Tetap masuk di HP ini
          </label>

          {error && (
            <div role="alert" style={{ background: "var(--danger-light)", color: "var(--danger)", padding: "10px 14px", borderRadius: 8, fontSize: 14 }}>
              {error}
            </div>
          )}

          <button className="btn-rust" type="submit" disabled={loading}
            style={{ width: "100%", justifyContent: "center", height: 54, fontSize: 16, borderRadius: 12 }}>
            {loading ? <Loader2 size={18} style={{ animation: "spin 1s linear infinite" }} /> : "Masuk"}
          </button>
        </form>

        <p style={{ fontSize: 13, color: "var(--steel)", textAlign: "center", marginTop: "auto" }}>
          Pemilik bengkel? <Link href="/login" style={{ color: "var(--rust)", fontWeight: 600 }}>Masuk di sini →</Link>
        </p>
      </div>
    </div>
  );
}
