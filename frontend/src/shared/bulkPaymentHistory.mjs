import { historyErrors } from "./paymentHistory.mjs";

export const BULK_COLUMNS = "NRC,Phone,Property,Unit,Month,Amount,Date paid,Method,Reference,Notes\r\n";

export function bulkHistoryErrors(rows, today) {
  const errors = [];
  if (!rows.length || rows.length > 100) errors.push("Add between 1 and 100 payment rows.");
  const next = new Date(`${today.slice(0, 7)}-01T00:00:00Z`);
  next.setUTCMonth(next.getUTCMonth() + 1);
  const maxMonth = next.toISOString().slice(0, 7);
  rows.forEach((row, index) => {
    const prefix = `Row ${index + 1}: `;
    if (!row.nrc?.trim() && !row.phone?.trim()) errors.push(prefix + "Enter the tenant's NRC or phone number.");
    const nrc = (row.nrc || "").replace(/[\s/-]/g, "");
    if (nrc && !/^\d{9}$/.test(nrc)) errors.push(prefix + "Enter a full NRC, for example 123456/10/1.");
    if (row.phone && (!/^\+?[\d\s().-]+$/.test(row.phone) || row.phone.replace(/\D/g, "").length < (row.phone.startsWith("+") ? 8 : 9)))
      errors.push(prefix + "Enter a valid tenant phone number.");
    if ((row.nrc || "").length > 40 || (row.phone || "").length > 40 ||
      (row.property || "").length > 180 || (row.unit || "").length > 120)
      errors.push(prefix + "Shorten the tenant identifier, property or unit.");
    if (row.month > maxMonth) errors.push(prefix + "Only months up to next month can be recorded.");
    errors.push(...historyErrors("matched-on-server", [row], today).map((error) => error.replace(/^Row 1: /, prefix)));
  });
  return errors;
}

export function bulkRequest(rows) {
  return { rows: rows.map(({ error, ...row }) => row) };
}

export function bulkApiErrors(error) {
  if (!error.data || typeof error.data !== "object") return [error.message || "Could not complete this request. Try again."];
  const messages = [];
  const walk = (value, label) => {
    if (Array.isArray(value)) value.forEach((item, i) => walk(item, label === "rows" ? `Row ${i + 1}` : label));
    else if (value && typeof value === "object") Object.entries(value).forEach(([key, item]) => walk(item, `${label}${label ? ": " : ""}${key}`));
    else messages.push(label && label !== "detail" ? `${label}: ${value}` : String(value));
  };
  Object.entries(error.data).forEach(([key, value]) => walk(value, key));
  return messages.length ? messages : [error.message];
}
