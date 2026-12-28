// =============================================================================
// === frontend/lib/appVersion.ts ===
// =============================================================================
// 28 Dec 2026 — "a newer Arthasee is live" for a page that is already open.
// After a deploy an open page keeps running the code it was loaded with, so a
// fix looks as if it does not work. Every build carries its own id and puts
// the same id in /version.json; when the two differ, a newer version is live.
//
// Nothing here may get in the way of work: no connection, a missing file or a
// strange answer all mean "nothing to say", and the page never reloads itself.
import { useCallback, useEffect, useRef, useState } from "react";

const MINUTE = 60_000;
export const CHECK_EVERY = 5 * MINUTE;
/** Seen twice, this far apart: a deploy that is still copying files is not announced. */
export const CONFIRM_AFTER = 30_000;
export const SNOOZE_FOR = 60 * MINUTE;

/** The id of the code this page runs; "" in `npm run dev`, which switches the check off. */
const RUNNING = process.env.NEXT_PUBLIC_APP_VERSION ?? "";

export function readVersion(body: unknown): string | null {
  const version = (body as { version?: unknown } | null)?.version;
  return typeof version === "string" && /^[\w-]{4,64}$/.test(version) ? version : null;
}

async function liveVersion(): Promise<string | null> {
  try {
    const response = await fetch(`/version.json?t=${Date.now()}`, {
      cache: "no-store", signal: AbortSignal.timeout(10_000),   // a hanging request must not block the next check
    });
    return response.ok ? readVersion(await response.json()) : null;
  } catch {
    return null;
  }
}

export function useNewVersion(): { available: boolean; later: () => void } {
  const [available, setAvailable] = useState(false);
  const seen = useRef<{ version: string; at: number } | null>(null);
  const quietUntil = useRef(0);

  useEffect(() => {
    if (!RUNNING) return;
    let stopped = false;
    let checking = false;
    let confirm: ReturnType<typeof setTimeout> | undefined;

    async function check() {
      if (stopped || checking || document.visibilityState !== "visible") return;
      checking = true;
      const live = await liveVersion();
      checking = false;
      if (stopped || !live) return;
      if (live === RUNNING) {
        seen.current = null;
        setAvailable(false);
        return;
      }
      const now = Date.now();
      if (seen.current?.version !== live) seen.current = { version: live, at: now };
      const wait = seen.current.at + CONFIRM_AFTER - now;
      if (wait > 0) {
        clearTimeout(confirm);
        confirm = setTimeout(check, wait);
      } else if (now >= quietUntil.current) {
        setAvailable(true);
      }
    }

    check();
    const timer = setInterval(check, CHECK_EVERY);
    document.addEventListener("visibilitychange", check);
    return () => {
      stopped = true;
      clearInterval(timer);
      clearTimeout(confirm);
      document.removeEventListener("visibilitychange", check);
    };
  }, []);

  const later = useCallback(() => {
    quietUntil.current = Date.now() + SNOOZE_FOR;
    setAvailable(false);
  }, []);

  return { available, later };
}
