// Mirrors backend billing/services.py record_tenant_payment: one amount is spread over a
// tenant's open invoices, oldest first. The server decides; this only previews it.
const cents = (value) => Math.round(Number(String(value ?? 0).replace(/,/g, "")) * 100);

export function oldestFirst(invoices) {
  const key = (invoice) => invoice.period_start || invoice.due_date || "";
  return [...invoices].sort(
    (a, b) => key(a).localeCompare(key(b)) || (a.due_date || "").localeCompare(b.due_date || "") || String(a.reference).localeCompare(String(b.reference)),
  );
}

/** Rows for each invoice the money reaches, what is owed in all, and what is left over. */
export function allocatePayment(invoices, amount) {
  const ordered = oldestFirst(invoices);
  const owed = ordered.reduce((sum, invoice) => sum + cents(invoice.balance), 0);
  let remaining = cents(amount);
  const rows = [];
  for (const invoice of ordered) {
    if (remaining <= 0) break;
    const balance = cents(invoice.balance);
    const applied = Math.min(remaining, balance);
    if (applied <= 0) continue;
    rows.push({ id: invoice.id, reference: invoice.reference, applied: applied / 100, balanceAfter: (balance - applied) / 100 });
    remaining -= applied;
  }
  return { rows, owed: owed / 100, surplus: Math.max(0, remaining) / 100 };
}
