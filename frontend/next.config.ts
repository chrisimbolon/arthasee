import type { NextConfig } from "next";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// 28 Dec 2026 — the id "prebuild" wrote to public/version.json, put inside the
// build as well: an open page compares the two (lib/appVersion.ts). "" (dev,
// or no file) switches that check off.
function builtVersion(): string {
  if (process.env.NODE_ENV !== "production") return "";
  try {
    return JSON.parse(readFileSync(join(process.cwd(), "public", "version.json"), "utf8")).version ?? "";
  } catch {
    return "";
  }
}

const nextConfig: NextConfig = {
  reactStrictMode: true,
  env: { NEXT_PUBLIC_APP_VERSION: builtVersion() },
  // Static export — the whole reason this change exists. Produces
  // pure HTML/CSS/JS with zero running Node process, served directly
  // by Caddy exactly like kla's Vite frontend already is. Only
  // possible because every page in this app is "use client" with no
  // server-side rendering or API routes — worth remembering if a
  // future feature ever needs real server-side work, since that
  // would break this.
  output: "export",
  // Next's built-in Image Optimization API needs a running server,
  // which static export doesn't have. Not currently used anywhere in
  // this app, but set defensively so a future next/image usage fails
  // loudly at build time instead of silently at runtime.
  images: { unoptimized: true },
};

export default nextConfig;
