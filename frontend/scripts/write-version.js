#!/usr/bin/env node
// =============================================================================
// === frontend/scripts/write-version.js ===
// =============================================================================
// 28 Dec 2026 — writes public/version.json, so a page that is already open can
// notice that a newer Arthasee is live (lib/appVersion.ts).
//
// next.config.ts puts the same id inside the build. The file is made fresh by
// every build ("prebuild" in package.json) and is never committed.
"use strict";

const fs = require("fs");
const path = require("path");

// On GitHub: the commit, so building one commit twice gives one version.
const version = process.env.GITHUB_SHA
  ? process.env.GITHUB_SHA.slice(0, 12)
  : `local-${Date.now().toString(36)}`;

fs.writeFileSync(path.join(__dirname, "..", "public", "version.json"), JSON.stringify({ version }) + "\n");
console.log(`write-version: ${version}`);
