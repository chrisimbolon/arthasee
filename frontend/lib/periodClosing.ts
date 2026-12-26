// 26 Dec 2026 — "Tutup Buku" rules for the page. The backend enforces them
// (AccountingPeriod.close()); this only decides what to preselect and when to
// switch the button off, with the reason written under it.
import type { AccountingPeriod } from "@/lib/api/accounting";
import { formatDateID } from "@/lib/format";

type Period = Pick<AccountingPeriod, "start_date" | "end_date" | "is_closed" | "closed_at">;

/** The day after an ISO date, built from its parts (never through UTC). */
function nextDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  const next = new Date(y, m - 1, d + 1);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${next.getFullYear()}-${pad(next.getMonth() + 1)}-${pad(next.getDate())}`;
}

/** Why this open month can't be closed yet, or null if it can. */
export function closeBlockedReason(period: Period, today: string): string | null {
  if (period.closed_at) {
    return "Periode ini sudah pernah ditutup, jadi tidak bisa ditutup ulang.";
  }
  if (period.end_date >= today) {
    return `Bulan ini belum berakhir. Bisa ditutup mulai ${formatDateID(nextDay(period.end_date))}.`;
  }
  return null;
}

/**
 * The month to show first: the oldest one that can be closed, else the
 * running month, else whatever is first in the list.
 */
export function defaultPeriod<T extends Period>(periods: T[], today: string): T | undefined {
  const closable = periods
    .filter((p) => !p.is_closed && closeBlockedReason(p, today) === null)
    .sort((a, b) => a.start_date.localeCompare(b.start_date));
  return closable[0]
    ?? periods.find((p) => p.start_date <= today && today <= p.end_date)
    ?? periods[0];
}
