// Month checklist helpers: pure, so they are tested without a browser.
// The server is authoritative; these only prefill amounts and catch obvious mistakes.

export const STATUS_LABELS = {
  paid: "Paid",
  part_paid: "Part paid",
  not_paid: "Not paid",
  not_billed: "Not billed yet",
  pending: "Online payment being confirmed",
};

export const COVER_CHOICES = [
  { value: "0", label: "This month" },
  { value: "1", label: "This month + 1 ahead" },
  { value: "2", label: "This month + 2 ahead" },
  { value: "3", label: "This month + 3 ahead" },
  { value: "custom", label: "Custom amount" },
];

const cents = (value) => Math.round(Number(value || 0) * 100);
const money = (c) => (c / 100).toFixed(2);

// What "this month + n ahead" costs: what is still owed now plus the next n payable
// months the server listed (paid months are already skipped there).
export function amountFor(row, choice) {
  const ahead = Number(choice);
  if (!Number.isInteger(ahead) || ahead < 0) return "";
  const months = (row.ahead || []).slice(0, ahead);
  if (months.length < ahead) return "";
  return money(cents(row.owed) + months.reduce((sum, m) => sum + cents(m.balance), 0));
}

// The choices that make sense for a row: none for a pending payment, advance-only when
// the month is already paid, and only as many months ahead as the lease still has.
export function choicesFor(row) {
  if (row.status === "pending") return [];
  const ahead = (row.ahead || []).length;
  return COVER_CHOICES.filter(({ value }) => {
    if (value === "custom") return true;
    const n = Number(value);
    if (n > ahead) return false;
    return !(n === 0 && cents(row.owed) <= 0);
  });
}

export function defaultChoice(row) {
  return cents(row.owed) > 0 ? "0" : (row.ahead || []).length ? "1" : "custom";
}

export const isCurrentMonth = (month, today) => month === today.slice(0, 7);

export function maxMonth(today) {
  const [y, m] = today.slice(0, 7).split("-").map(Number);
  const next = new Date(Date.UTC(y, m, 1));
  return next.toISOString().slice(0, 7);
}

const validDate = (value, today) =>
  /^\d{4}-\d{2}-\d{2}$/.test(value) &&
  value <= today &&
  !Number.isNaN(Date.parse(value)) &&
  new Date(value).toISOString().slice(0, 10) === value;

export function checklistErrors({ property, month, picks, today }) {
  const errors = [];
  if (!property) errors.push("Choose a property.");
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month || "") || month > maxMonth(today))
    errors.push("Choose this month, next month or an earlier month.");
  const chosen = Object.values(picks || {});
  if (!chosen.length) errors.push("Tick at least one tenant who paid.");
  if (chosen.length > 100) errors.push("Tick at most 100 tenants in one save.");
  for (const pick of chosen) {
    const who = pick.label || "A row";
    if (!/^\d+(\.\d{1,2})?$/.test(pick.amount || "") || Number(pick.amount) <= 0 || Number(pick.amount) >= 1e10)
      errors.push(`${who}: enter an amount above zero with at most two decimal places.`);
    if (!validDate(pick.paid_on || "", today)) errors.push(`${who}: choose a payment date, up to today.`);
    if (!["cash", "mobile_money", "bank_transfer", "card", "cheque"].includes(pick.method))
      errors.push(`${who}: choose a payment method.`);
    if ((pick.reference || "").length > 80) errors.push(`${who}: shorten the reference.`);
  }
  return errors;
}

export function requestBody({ property, month, picks, sendReceipts }) {
  return {
    property,
    month,
    send_receipts: Boolean(sendReceipts),
    rows: Object.entries(picks)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([row, p]) => ({
        row,
        amount: p.amount,
        paid_on: p.paid_on,
        method: p.method,
        reference: (p.reference || "").trim(),
      })),
  };
}

const monthName = (iso) =>
  new Date(`${iso.slice(0, 7)}-01T00:00:00Z`).toLocaleString("en-GB", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });

// "Dec 2026, Feb 2027 (part)" from a preview row's allocations.
export function coverText(allocations = []) {
  return allocations
    .map((a) => `${monthName(a.month)}${Number(a.balance_after) > 0 ? " (part)" : ""}`)
    .join(", ");
}

// After a refresh, move each pick whose row id disappeared to the row of the same lease
// (a lease row becomes an invoice row once its invoice exists), and recompute amounts
// that came from a "this month / + n ahead" choice. Typed (custom) amounts, dates,
// methods and references are kept. Picks with no matching row are dropped rather than
// sent with a stale id.
export function rebindPicks(picks, rows) {
  // Only called with a successfully loaded sheet: an empty one clears every pick.
  if (!rows.length) return Object.keys(picks).length ? {} : picks;
  const byId = new Map(rows.map((r) => [r.row, r]));
  const byLease = new Map(rows.map((r) => [r.lease, r]));
  let changed = false;
  const next = {};
  for (const [id, pick] of Object.entries(picks)) {
    const row = byId.get(id) || byLease.get(pick.lease);
    if (!row || (row.row !== id && (picks[row.row] || next[row.row]))) { changed = true; continue; }
    let updated = pick;
    if (pick.choice !== "custom") {
      const amount = amountFor(row, pick.choice);
      if (amount && amount !== pick.amount) updated = { ...pick, amount };
      else if (!amount) updated = { ...pick, choice: "custom" };
    }
    if (updated !== pick || row.row !== id) changed = true;
    next[row.row] = updated;
  }
  return changed ? next : picks;
}
