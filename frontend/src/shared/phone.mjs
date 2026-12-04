// Mirrors backend/apps/tenants/phone.py. Keep the two in step.
const PREFIXES = { mtn: ["96", "76", "56"], airtel: ["97", "77", "57"], zamtel: ["95", "75", "55"] };
const BY_PREFIX = Object.fromEntries(Object.entries(PREFIXES).flatMap(([name, list]) => list.map((p) => [p, name])));

/** "+260971234567" from 0971234567, 971234567, 260…, +260… or 00260… (any spacing); else null. */
export function normalizeZambianMobile(value) {
  const text = String(value ?? "").trim();
  // Only digits, a leading "+", and spaces, dashes, dots or brackets are formatting.
  if (!/^\+?[\d\s().-]+$/.test(text)) return null;
  const raw = text.replace(/[\s().-]/g, "");
  let digits = raw.replace(/\D/g, "");
  if (raw.startsWith("00")) digits = digits.slice(2);
  else if (!raw.startsWith("+") && digits.startsWith("0") && digits.length === 10) digits = `260${digits.slice(1)}`;
  else if (!raw.startsWith("+") && digits.length === 9) digits = `260${digits}`;
  return /^260(?:5[567]\d{7}|[79]\d{8})$/.test(digits) ? `+${digits}` : null;
}

/** "mtn" | "airtel" | "zamtel", or "" when the number is incomplete or the prefix is not recognised. */
export function detectOperator(value) {
  const phone = normalizeZambianMobile(value);
  return (phone && BY_PREFIX[phone.slice(4, 6)]) || "";
}

/** The message to show for a number we cannot use, or "" when it is a mobile number on a known network. */
export function mobileNumberError(value) {
  if (!isValidMobile(value)) return "Enter a valid Zambian mobile number.";
  return detectOperator(value) ? "" : "We do not recognise this number's mobile network. Check the number.";
}

/** Whether the number is complete and valid, ignoring which network it is on. */
export const isValidMobile = (value) => normalizeZambianMobile(value) !== null;
