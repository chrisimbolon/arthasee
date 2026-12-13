// =============================================================================
// === frontend/lib/mechanicPhone.ts ===
// =============================================================================
// 13 Dec 2026 — mechanic phone + PIN login. The SAME rules as the
// backend (apps/workorders/mechanic_accounts.py): the form checks them
// first so the person gets the message without a round trip, and the
// server checks them again (it is the one that counts).
//
//   "0812 3456 7890" / "+62 812-3456-7890" / "62 812..." / "812..."
//     -> "6281234567890"          (normalizeLoginPhone)
//   "6281234567890" -> "0812-3456-7890"   (formatLoginPhone)

export const PHONE_INVALID_MESSAGE = "No. HP tidak valid. Contoh: 0812 3456 7890.";
export const PIN_FORMAT_MESSAGE = "PIN harus 6 angka.";
export const PIN_WEAK_MESSAGE = "PIN terlalu mudah ditebak (mis. 111111 atau 123456). Pilih angka lain.";

/** Normalized "62..." digits, or null if this isn't an Indonesian mobile number. */
export function normalizeLoginPhone(raw: string | null | undefined): string | null {
  const text = (raw ?? "").trim();
  if (!/^\+?[\d\s\-().]+$/.test(text)) return null;
  const digits = text.replace(/\D/g, "");
  let local: string;
  if (digits.startsWith("62")) local = "0" + digits.slice(2);
  else if (digits.startsWith("0")) local = digits;
  else if (digits.startsWith("8")) local = "0" + digits;
  else return null;
  if (!local.startsWith("08") || local.length < 10 || local.length > 13) return null;
  return "62" + local.slice(1);
}

export function formatLoginPhone(normalized: string | null | undefined): string {
  if (!normalized) return "";
  const local = normalized.startsWith("62") ? "0" + normalized.slice(2) : normalized;
  return [local.slice(0, 4), local.slice(4, 8), local.slice(8)].filter(Boolean).join("-");
}

/** All one digit (000000) or a straight run up/down (123456, 654321). */
export function isWeakPin(pin: string): boolean {
  if (new Set(pin).size === 1) return true;
  const steps = new Set<number>();
  for (let i = 1; i < pin.length; i++) steps.add(Number(pin[i]) - Number(pin[i - 1]));
  return steps.size === 1 && (steps.has(1) || steps.has(-1));
}

/** null when fine, otherwise the message to show. */
export function newPinProblem(pin: string): string | null {
  if (!/^\d{6}$/.test(pin)) return PIN_FORMAT_MESSAGE;
  if (isWeakPin(pin)) return PIN_WEAK_MESSAGE;
  return null;
}

/** Keeps only digits, max 6 — for PIN inputs. */
export function pinInput(value: string): string {
  return value.replace(/\D/g, "").slice(0, 6);
}
