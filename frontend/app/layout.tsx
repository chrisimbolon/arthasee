import { AuthProvider } from "@/context/AuthContext";
import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Arthasee — ERP Bengkel",
  description: "Data pelanggan, riwayat kendaraan, dan pengingat servis dalam satu tempat.",
};

// 14 Dec 2026 — "Arthasee di HP". viewportFit "cover" lets the phone bars use
// env(safe-area-inset-*) on iPhones with a notch / home indicator; zoom stays
// allowed (no maximumScale) so nobody is stuck with text too small to read.
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#EDEBE5",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="id">
      <body>
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
