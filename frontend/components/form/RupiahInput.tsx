"use client";
// =============================================================================
// === frontend/components/form/RupiahInput.tsx ===
// =============================================================================
// 11 Dec 2026 — one money field for every price a person types (Tambah/Ubah
// Jasa, Tambah/Ubah Part). Seen live: a plain <input type="number"> shows
// "30000" with no thousands separator, so Rp 30.000 and Rp 300.000 look alike
// at a glance; its arrows step by Rp 1; and in some browsers the mouse wheel
// changes a focused value without anyone noticing.
//
// This field:
//   - shows Indonesian grouping while typing: 30000 -> "30.000", with "Rp" in
//     front; a comma starts at most 2 decimals ("1.234,50"), for the rare
//     stored price that has them;
//   - accepts digits only (anything else, "-" included, is dropped, so a
//     pasted "Rp 30.000" becomes 30000);
//   - is type="text" + inputMode="numeric": no arrows, no wheel changes, a
//     number keypad on phones;
//   - keeps the caret where the person is typing, even as dots appear;
//   - caps at 10 digits before the comma — the backend's DecimalField(12, 2).
//
// The VALUE is never the formatted text: onChange gets a plain canonical
// string — "30000", "1234.5", or "" when empty — that Number() reads exactly,
// so the forms' payload code does not change. Seed a form from an API value
// with toRupiahValue("250000.00") -> "250000".
import { CSSProperties, useLayoutEffect, useRef } from "react";

export const RUPIAH_MAX_INTEGER_DIGITS = 10; // DecimalField(max_digits=12, decimal_places=2)
const CANONICAL = /^\d*(\.\d{0,2})?$/;

// API/stored value -> canonical form value. "250000.00" -> "250000",
// "1234.50" -> "1234.50", 40000 -> "40000", null/"" -> "". Anything that is not
// a plain non-negative decimal is returned as typed digits only, never guessed.
export function toRupiahValue(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "";
  const s = String(value).trim();
  if (s === "") return "";
  const m = /^(\d+)(?:\.(\d+))?$/.exec(s);
  if (!m) return parseTypedRupiah(s);
  const intPart = m[1].replace(/^0+(?=\d)/, "");
  const frac = (m[2] ?? "").slice(0, 2);
  return frac === "" || /^0+$/.test(frac) ? intPart : `${intPart}.${frac}`;
}

// What the person typed (formatted or not) -> canonical. Digits and the FIRST
// comma survive; the comma is the decimal mark (id-ID), at most 2 decimals.
export function parseTypedRupiah(raw: string): string {
  const s = raw.replace(/[^\d,]/g, "");
  const comma = s.indexOf(",");
  let intPart = (comma < 0 ? s : s.slice(0, comma)).replace(/^0+(?=\d)/, "");
  const frac = comma < 0 ? null : s.slice(comma + 1).replace(/,/g, "").slice(0, 2);
  if (intPart.length > RUPIAH_MAX_INTEGER_DIGITS) intPart = intPart.slice(0, RUPIAH_MAX_INTEGER_DIGITS);
  if (intPart === "" && frac === null) return "";
  if (intPart === "") intPart = "0";
  return frac === null ? intPart : `${intPart}.${frac}`;
}

// Canonical -> what the field shows. "30000" -> "30.000", "1234.5" -> "1.234,5",
// "12." -> "12," (mid-typing). A non-canonical value is shown as-is.
export function formatRupiahInput(value: string): string {
  if (!CANONICAL.test(value)) return value;
  const [intPart, frac] = value.split(".");
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return frac === undefined ? grouped : `${grouped},${frac}`;
}

// Digits and comma are the only characters the caret is counted against.
function countKept(text: string): number {
  return text.replace(/[^\d,]/g, "").length;
}

export default function RupiahInput({
  value, onChange, id, required, disabled, placeholder = "0", style, ariaLabel,
}: {
  value: string;
  onChange: (canonical: string) => void;
  id?: string;
  required?: boolean;
  disabled?: boolean;
  placeholder?: string;
  style?: CSSProperties;
  ariaLabel?: string;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  // Kept characters (digits/comma) left of the caret at the last keystroke.
  const caretRef = useRef<number | null>(null);
  const display = formatRupiahInput(value);

  // After a re-render, put the caret back behind the same number of kept
  // characters, so typing in the middle of "1.250.000" does not jump to the end.
  useLayoutEffect(() => {
    const el = inputRef.current;
    const kept = caretRef.current;
    if (!el || kept === null || document.activeElement !== el) return;
    let i = 0;
    let seen = 0;
    while (i < el.value.length && seen < kept) {
      if (/[\d,]/.test(el.value[i])) seen += 1;
      i += 1;
    }
    el.setSelectionRange(i, i);
    caretRef.current = null;
  });

  return (
    <div style={{ position: "relative", ...style }}>
      <span aria-hidden="true" style={{
        position: "absolute", left: 12, top: "50%", transform: "translateY(-50%)",
        color: "var(--steel)", fontSize: 13, pointerEvents: "none",
      }}>Rp</span>
      <input
        ref={inputRef}
        id={id}
        className="input mono"
        type="text"
        inputMode="numeric"
        autoComplete="off"
        aria-label={ariaLabel}
        required={required}
        disabled={disabled}
        placeholder={placeholder}
        value={display}
        style={{ paddingLeft: 38, width: "100%", boxSizing: "border-box" }}
        onChange={(e) => {
          const raw = e.target.value;
          const caret = e.target.selectionStart ?? raw.length;
          caretRef.current = countKept(raw.slice(0, caret));
          onChange(parseTypedRupiah(raw));
        }}
      />
    </div>
  );
}
